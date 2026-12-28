from __future__ import annotations

import hashlib
import os
from pathlib import Path

import regex
from pydantic import Field

from agents.registry import PROTECTED
from monitoring.redaction import find_secrets
from tools.base import ApprovalRequired, Denied, Tool, ToolContext, ToolInput, ToolResult, clip, untrusted
from tools.filesystem.confine import PathRefused, resolve_inside
from tools.git.repository import ProjectRepo

_SKIP = {".git", "node_modules", ".next", "__pycache__", ".venv"}
MAX_FILE_BYTES = 400_000


def _path(context: ToolContext, relative: str) -> Path:
    try:
        return resolve_inside(context.root, relative)
    except PathRefused as error:
        raise Denied(str(error)) from None


class ListFiles(ToolInput):
    path: str = Field(default=".", description="Folder, relative to the project root.")
    depth: int = Field(default=3, ge=1, le=8)


def list_files(context: ToolContext, args: ListFiles) -> ToolResult:
    base = _path(context, args.path)
    if not base.is_dir():
        return ToolResult(f"There is no folder '{args.path}'.", ok=False)
    lines: list[str] = []
    for folder, dirs, files in os.walk(base):
        relative = Path(folder).relative_to(base)
        dirs[:] = sorted(d for d in dirs if d not in _SKIP)
        if len(relative.parts) >= args.depth:
            lines += [f"{(relative / d).as_posix()}/ ..." for d in dirs]
            dirs[:] = []
            continue
        lines += [
            f"{(relative / f).as_posix()}  {(Path(folder) / f).lstat().st_size}"
            for f in sorted(files)
            if f != ".git"
        ]
        if len(lines) > 1500:
            lines.append("... more files; list a subfolder")
            break
    return ToolResult(untrusted(f"files in {args.path}", "\n".join(lines) or "(empty)"))


class ReadFile(ToolInput):
    path: str
    start_line: int = Field(default=1, ge=1)
    max_lines: int = Field(default=800, ge=1, le=3000)


def read_file(context: ToolContext, args: ReadFile) -> ToolResult:
    if PROTECTED.match_file(args.path):
        raise Denied("environment files may hold secrets and cannot be read")
    path = _path(context, args.path)
    if not path.is_file():
        return ToolResult(f"There is no file '{args.path}'.", ok=False)
    raw = path.read_bytes()
    if b"\0" in raw[:4000]:
        return ToolResult(f"'{args.path}' is a binary file of {len(raw)} bytes.", ok=False)
    lines = raw.decode(errors="replace").splitlines()
    chosen = lines[args.start_line - 1 : args.start_line - 1 + args.max_lines]
    numbered = "\n".join(f"{args.start_line + i:>5}  {line}" for i, line in enumerate(chosen))
    note = f"\n({len(lines)} lines in total)" if len(chosen) < len(lines) else ""
    return ToolResult(untrusted(args.path, clip(numbered, 60_000)) + note)


class SearchFiles(ToolInput):
    pattern: str = Field(
        max_length=300, description="Text to find, or a regular expression if `regex` is true."
    )
    path: str = "."
    regex: bool = False


def search_files(context: ToolContext, args: SearchFiles) -> ToolResult:
    base = _path(context, args.path)
    try:
        expression = regex.compile(args.pattern if args.regex else regex.escape(args.pattern))
    except regex.error as error:
        return ToolResult(f"The regular expression is not valid: {error}", ok=False)
    hits: list[str] = []
    for folder, dirs, files in os.walk(base):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP)
        for name in sorted(files):
            path = Path(folder, name)
            relative = path.relative_to(context.root).as_posix()
            if path.is_symlink() or path.stat().st_size > MAX_FILE_BYTES or PROTECTED.match_file(relative):
                continue
            for number, line in enumerate(path.read_bytes().decode(errors="replace").splitlines(), 1):
                try:
                    found = expression.search(line[:400], timeout=1)
                except TimeoutError:  # some expressions take forever, and would stop the whole worker
                    return ToolResult("That expression takes too long. Use a simpler one.", ok=False)
                if found:
                    hits.append(f"{relative}:{number}: {line.strip()[:240]}")
                    if len(hits) >= 200:
                        return ToolResult(untrusted("search", "\n".join(hits)) + "\n(stopped at 200 matches)")
    return ToolResult(untrusted("search", "\n".join(hits)) if hits else "No matches.")


def _check_write(context: ToolContext, relative: str, content: str | None) -> None:
    path = _path(context, relative)
    if not context.may_write(relative):
        raise Denied(f"your role may not write '{relative}'")
    if content is not None:
        if len(content.encode()) > MAX_FILE_BYTES:
            raise Denied("the file is too large")
        if secrets := find_secrets(content):
            kinds = ", ".join(sorted({kind for kind, _ in secrets}))
            raise Denied(
                f"the content seems to contain a secret ({kinds}). Use an environment variable instead"
            )
    if not context.in_task_scope(relative):
        if not path.exists():
            raise Denied(
                f"'{relative}' is outside this task's paths: {', '.join(context.write_paths) or 'none'}"
            )
        raise ApprovalRequired(
            f"Change {relative}, which is outside task {context.task_key}",
            f"The agent wants to change '{relative}'. The approved task covers only: {', '.join(context.write_paths)}.",
            _fingerprint(path),
        )


def _fingerprint(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""


class WriteFile(ToolInput):
    path: str
    content: str


def check_write_file(context: ToolContext, args: WriteFile) -> None:
    _check_write(context, args.path, args.content)
    path = _path(context, args.path)
    # Edits show what changes. Replacing a whole file that the owner already had does not.
    if (
        context.workflow != "new_app"
        and path.is_file()
        and path.stat().st_size > 2000
        and ProjectRepo.existed_at(context.root, "main", args.path)
        and len(args.content) < path.stat().st_size * 0.5
    ):
        raise ApprovalRequired(
            f"Replace most of {args.path}",
            f"The new version of '{args.path}' is less than half as long as your existing file, so code would be lost.",
            _fingerprint(path),
        )


def write_file(context: ToolContext, args: WriteFile) -> ToolResult:
    path = _path(context, args.path)
    if path.is_dir():
        return ToolResult(f"'{args.path}' is a folder.", ok=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    existed = path.exists()
    path.write_text(args.content)
    return ToolResult(
        f"{'Replaced' if existed else 'Created'} {args.path} ({args.content.count(chr(10)) + 1} lines)."
    )


class EditFile(ToolInput):
    path: str
    old_text: str = Field(min_length=1, description="Exact text to replace. It must occur exactly once.")
    new_text: str


def check_edit_file(context: ToolContext, args: EditFile) -> None:
    _check_write(context, args.path, args.new_text)


def edit_file(context: ToolContext, args: EditFile) -> ToolResult:
    path = _path(context, args.path)
    if not path.is_file():
        return ToolResult(f"There is no file '{args.path}'.", ok=False)
    text = path.read_text(errors="strict")
    count = text.count(args.old_text)
    if count != 1:
        return ToolResult(
            f"The text to replace occurs {count} times in {args.path}. It must occur exactly once.", ok=False
        )
    path.write_text(text.replace(args.old_text, args.new_text, 1))
    return ToolResult(f"Edited {args.path}.")


class DeleteFile(ToolInput):
    path: str
    reason: str = Field(min_length=5, max_length=500)


def check_delete_file(context: ToolContext, args: DeleteFile) -> None:
    path = _path(context, args.path)
    if not context.may_write(args.path):
        raise Denied(f"your role may not delete '{args.path}'")
    if not path.is_file():
        raise Denied(f"there is no file '{args.path}'")
    # A file this very task created can go without asking; it was never anyone else's.
    if context.in_task_scope(args.path) and not ProjectRepo.existed_at(
        context.root, context.base_commit, args.path
    ):
        return
    raise ApprovalRequired(
        f"Delete {args.path}", f"Reason given by the agent: {args.reason}", _fingerprint(path)
    )


def delete_file(context: ToolContext, args: DeleteFile) -> ToolResult:
    _path(context, args.path).unlink()
    return ToolResult(f"Deleted {args.path}.")


TOOLS = [
    Tool("list_files", "List files and folders with their sizes.", ListFiles, list_files),
    Tool("read_file", "Read a text file with line numbers.", ReadFile, read_file),
    Tool("search_files", "Search file contents in the project.", SearchFiles, search_files),
    Tool("write_file", "Create a file, or replace a whole file.", WriteFile, write_file, check_write_file),
    Tool("edit_file", "Replace one exact piece of text in a file.", EditFile, edit_file, check_edit_file),
    Tool(
        "delete_file", "Delete a file. Needs the owner's approval unless this task created it.",
        DeleteFile, delete_file, check_delete_file,
    ),
]  # fmt: skip
