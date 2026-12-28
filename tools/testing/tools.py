from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from typing import Any

import yaml
from openapi_spec_validator import validate
from openapi_spec_validator.validation.exceptions import OpenAPIValidationError
from pydantic import Field

from database.session import session_scope
from monitoring.redaction import find_secrets
from sandbox.execution.client import SandboxClient, SandboxRejected, SandboxUnavailable
from sandbox.execution.protocol import AuditSpec, ExecSpec
from sandbox.policies.commands import CommandRejected, check_relative_path
from tools.base import Denied, Tool, ToolContext, ToolInput, ToolResult, clip, untrusted
from tools.filesystem.confine import resolve_inside
from tools.testing.reports import save_report
from tools.testing.suites import detect_suites, run_suite


class RunTests(ToolInput):
    folder: str = Field(default="", description="Run only the suite in this folder. Empty runs every suite.")
    paths: list[str] = Field(default=[], max_length=20, description="Test files, relative to `folder`.")
    name_filter: str = Field(default="", max_length=200, description="Run only tests whose names match.")


def check_run_tests(context: ToolContext, args: RunTests) -> None:
    if args.paths and not args.folder:
        raise Denied("give `folder` together with `paths`")
    try:
        for path in [args.folder or ".", *args.paths]:
            check_relative_path(path)
    except CommandRejected as error:
        raise Denied(str(error)) from None
    if any(p.startswith("-") for p in args.paths):
        raise Denied("paths may not be options")


def run_tests(context: ToolContext, args: RunTests) -> ToolResult:
    suites = detect_suites(context.root)
    if args.folder:
        suites = [s for s in suites if s.folder == str(PurePosixPath(args.folder))]
    if not suites:
        return ToolResult("not_executed: no test suite was found.", ok=False)
    results = [
        run_suite(context.sandbox, context.root, s, paths=args.paths, name_filter=args.name_filter)
        for s in suites
    ]
    with session_scope() as session:
        for result in results:
            save_report(session, context.project_id, context.task_id, context.attempt, result, "agent", None)
    text = "\n\n".join(r.describe() for r in results)
    return ToolResult(untrusted("test results", clip(text)), ok=all(r.state == "passed" for r in results))


class CheckOpenapi(ToolInput):
    path: str = "contracts/openapi.yaml"


def openapi_problem(root: Path, relative: str) -> str | None:
    path = resolve_inside(root, relative)
    if not path.is_file():
        return f"There is no file '{relative}'."
    try:
        document = yaml.safe_load(path.read_text())
        if not isinstance(document, dict) or not document.get("paths"):
            return "The contract does not describe any paths."
        if _external_reference(document):
            return "References to other files or addresses are not allowed. Keep everything in one file."
        validate(document)
    except yaml.YAMLError as error:
        return f"The file is not valid YAML: {error}"
    except OpenAPIValidationError as error:
        return f"The contract is not valid OpenAPI: {error.message} (at {'/'.join(map(str, error.absolute_path))})"
    except Exception as error:  # the validator raises many kinds of errors for malformed references
        return f"The contract could not be validated: {type(error).__name__}: {error}"
    return None


def _external_reference(node: Any) -> bool:
    if isinstance(node, dict):
        reference = node.get("$ref")
        if isinstance(reference, str) and not reference.startswith("#"):
            return True
        return any(_external_reference(v) for v in node.values())
    return any(_external_reference(v) for v in node) if isinstance(node, list) else False


def check_openapi(context: ToolContext, args: CheckOpenapi) -> ToolResult:
    problem = openapi_problem(context.root, args.path)
    return ToolResult(problem or f"{args.path} is a valid OpenAPI document.", ok=problem is None)


class RunSecurityScan(ToolInput):
    pass


def security_scan(sandbox: SandboxClient, root: Path) -> dict[str, Any]:
    """Raw scanner results. A scanner that could not run is reported as such, never as clean."""
    scans: dict[str, Any] = {}
    commands = {
        "bandit": ["bandit", "-r", ".", "-f", "json", "-q", "-x", "./node_modules,./.venv"],
        "semgrep": ["semgrep", "scan", "--config", "/opt/devforce/semgrep-rules.yml", "--json", "--metrics=off",
                    "--disable-version-check", "--quiet", "."],
        "ruff-security": ["ruff", "check", "--isolated", "--select", "S", "--ignore", "S101", "--output-format", "json", "."],
    }  # fmt: skip
    for name, argv in commands.items():
        try:
            result = sandbox.execute(ExecSpec(argv=argv, timeout_seconds=240), root)
            data = json.loads(result.stdout)
        except (SandboxUnavailable, SandboxRejected) as error:
            scans[name] = {"ran": False, "error": str(error)}
            continue
        except ValueError:
            scans[name] = {"ran": False, "error": (result.stderr or result.stdout)[-1000:]}
            continue
        scans[name] = {"ran": True, "findings": _findings(name, data)}
    for manifest, ecosystem in (("requirements.txt", "python"), ("package-lock.json", "node")):
        for path in sorted(root.rglob(manifest)):
            if "node_modules" in path.parts or path.is_symlink():
                continue
            label = f"dependencies:{path.relative_to(root).as_posix()}"
            try:
                result = sandbox.audit(AuditSpec(ecosystem=ecosystem), path.parent)  # type: ignore[arg-type]
                scans[label] = {
                    "ran": True,
                    "findings": _vulnerabilities(ecosystem, json.loads(result.stdout)),
                }
            except (SandboxUnavailable, SandboxRejected) as error:
                scans[label] = {"ran": False, "error": str(error)}
            except (ValueError, KeyError, TypeError):
                scans[label] = {"ran": False, "error": (result.stderr or result.stdout)[-1000:]}
    secrets = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if path.is_file() and not path.is_symlink() and not {".git", "node_modules"} & set(relative.parts):
            if path.stat().st_size < 400_000:
                hits = find_secrets(path.read_bytes().decode(errors="replace"))
                secrets += [{"file": relative.as_posix(), "line": line, "rule": kind} for kind, line in hits]
    scans["secrets"] = {"ran": True, "findings": secrets}
    return scans


def _findings(name: str, data: Any) -> list[dict[str, Any]]:
    if name == "bandit":
        return [
            {"file": r["filename"].removeprefix("./"), "line": r["line_number"], "rule": r["test_id"],
             "severity": r["issue_severity"].lower(), "message": r["issue_text"]}
            for r in data["results"] if r["test_id"] != "B101"
        ]  # fmt: skip
    if name == "semgrep":
        return [
            {"file": r["path"], "line": r["start"]["line"], "rule": r["check_id"].split(".")[-1],
             "severity": r["extra"]["severity"].lower(), "message": r["extra"]["message"]}
            for r in data["results"]
        ]  # fmt: skip
    return [
        {"file": r["filename"].removeprefix("/work/"), "line": r["location"]["row"], "rule": r["code"],
         "message": r["message"]}
        for r in data
    ]  # fmt: skip


def _vulnerabilities(ecosystem: str, data: Any) -> list[dict[str, Any]]:
    if ecosystem == "python":
        return [
            {"package": d["name"], "version": d.get("version", ""), "rule": v["id"], "fixed_in": v.get("fix_versions", [])}
            for d in data["dependencies"] for v in d.get("vulns", [])
        ]  # fmt: skip
    return [
        {"package": name, "severity": v["severity"], "version": v.get("range", "")}
        for name, v in data["vulnerabilities"].items()
    ]


def run_security_scan(context: ToolContext, args: RunSecurityScan) -> ToolResult:
    return ToolResult(
        untrusted(
            "security scanners", clip(json.dumps(security_scan(context.sandbox, context.root), indent=1))
        )
    )


TOOLS = [
    Tool("run_tests", "Run the project's test suites in the sandbox and report the real results.", RunTests, run_tests, check_run_tests),
    Tool("check_openapi", "Check that an API contract is valid OpenAPI.", CheckOpenapi, check_openapi),
    Tool(
        "run_security_scan", "Run Bandit, Semgrep, Ruff's security rules, dependency audits and a secret search.",
        RunSecurityScan, run_security_scan,
    ),
]  # fmt: skip
