from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import Field

from sandbox.execution.client import SandboxRejected, unpack
from sandbox.execution.protocol import ExecSpec
from sandbox.policies.commands import CommandRejected, check_command, check_relative_path
from tools.base import Denied, Tool, ToolContext, ToolInput, ToolResult, clip, untrusted
from tools.filesystem.confine import resolve_inside
from tools.filesystem.files import _check_write
from tools.testing.suites import DependencyFailure, dependencies


class RunCommand(ToolInput):
    argv: list[str] = Field(
        description='Program and arguments, for example ["ruff", "check", "."]. No shell syntax.'
    )
    cwd: str = Field(default=".", description="Folder to run in, relative to the project root.")
    timeout_seconds: int = Field(default=120, ge=1, le=600)
    save_files: list[str] = Field(
        default=[],
        max_length=20,
        description="Files the command creates or changes that should be kept, relative to the project root. "
        "Everything else the command writes is discarded.",
    )


def check_run_command(context: ToolContext, args: RunCommand) -> None:
    try:
        check_command(args.argv)
        check_relative_path(args.cwd)
        for path in args.save_files:
            check_relative_path(path)
    except CommandRejected as error:
        raise Denied(str(error)) from None
    for path in args.save_files:
        _check_write(context, path, None)


def run_command(context: ToolContext, args: RunCommand) -> ToolResult:
    is_node = any(a in ("node", "npm", "npx") for a in args.argv[:2])
    folder = _manifest_folder(context.root, args.cwd, "package.json" if is_node else "requirements.txt")
    try:
        deps = (
            dependencies(context.sandbox, context.root, folder, "node" if is_node else "python")
            if folder
            else None
        )
        result = context.sandbox.execute(
            ExecSpec(
                argv=args.argv, cwd=args.cwd, timeout_seconds=args.timeout_seconds, collect=args.save_files,
                profile="node" if is_node else "python",
                python_deps=None if is_node else deps, node_deps=deps if is_node else None, node_dir=folder or ".",
            ),
            context.root,
        )  # fmt: skip
    except (DependencyFailure, SandboxRejected) as error:
        return ToolResult(str(error), ok=False)
    saved = []
    for name, content in unpack(result.collected_tar_b64).items():
        text = content.decode(errors="replace")
        _check_write(context, name, text)
        target = resolve_inside(context.root, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        saved.append(name)
    state = "stopped after the time limit" if result.timed_out else f"exit code {result.exit_code}"
    if result.out_of_memory:
        state += " (possibly out of memory)"
    output = clip(
        "\n".join(part for part in (result.stdout.rstrip(), result.stderr.rstrip()) if part) or "(no output)"
    )
    note = f"\nSaved: {', '.join(saved)}" if saved else ""
    return ToolResult(f"{state}{note}\n{untrusted(' '.join(args.argv)[:200], output)}", ok=result.ok)


def _manifest_folder(root: Path, cwd: str, manifest: str) -> str | None:
    folder = PurePosixPath(cwd)
    for candidate in [folder, *folder.parents]:
        if (root / candidate / manifest).is_file():
            return str(candidate)
    return None


class InstallDependencies(ToolInput):
    folder: str = Field(
        description="Folder that holds requirements.txt or package.json, for example 'backend'."
    )
    ecosystem: Literal["python", "node"]


def check_install(context: ToolContext, args: InstallDependencies) -> None:
    try:
        check_relative_path(args.folder)
    except CommandRejected as error:
        raise Denied(str(error)) from None


def install_dependencies(context: ToolContext, args: InstallDependencies) -> ToolResult:
    manifest = "requirements.txt" if args.ecosystem == "python" else "package.json"
    if not (context.root / args.folder / manifest).is_file():
        return ToolResult(f"There is no {args.folder}/{manifest}. Create it first.", ok=False)
    try:
        dependencies(context.sandbox, context.root, args.folder, args.ecosystem)
    except (DependencyFailure, SandboxRejected) as error:
        return ToolResult(str(error), ok=False)
    return ToolResult("Dependencies are installed. Install scripts were not run.")


TOOLS = [
    Tool(
        "run_command",
        "Run a program in the sandbox: python, pytest, ruff, mypy, alembic, node, npm run, npx and similar. "
        "Put with-postgres first to get an empty PostgreSQL in DATABASE_URL. There is no internet and no shell.",
        RunCommand, run_command, check_run_command,
    ),
    Tool(
        "install_dependencies",
        "Download the packages that requirements.txt or package.json lists, from the official registry.",
        InstallDependencies, install_dependencies, check_install,
    ),
]  # fmt: skip
