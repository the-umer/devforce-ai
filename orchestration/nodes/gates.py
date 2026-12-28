"""The deterministic checks that decide whether work is done.

Nothing here asks a model. Each check looks at files, runs commands in the sandbox,
or reads saved reports, and returns what it found.
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from agents.contracts import AcceptanceCriterion
from agents.registry import PROTECTED, matches
from database.models.enums import TestState, WorkflowType
from monitoring.redaction import find_secrets
from sandbox.execution.client import SandboxClient, SandboxRejected
from sandbox.execution.protocol import ExecSpec, ImageSpec
from sandbox.policies.commands import CommandRejected, check_command, check_relative_path
from tools.git.repository import ProjectRepo
from tools.testing.suites import DependencyFailure, Suite, SuiteResult, dependencies, detect_suites, run_suite


@dataclass
class Evidence:
    checks: list[dict[str, Any]] = field(default_factory=list)
    suites: list[SuiteResult] = field(default_factory=list)

    def add(self, name: str, passed: bool, detail: str = "", *, informational: bool = False) -> None:
        self.checks.append(
            {"name": name, "passed": passed, "detail": detail[-6000:], "informational": informational}
        )

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(c["passed"] or c["informational"] for c in self.checks)

    def failures(self) -> str:
        return "\n\n".join(
            f"{c['name']}: {c['detail'] or 'failed'}"
            for c in self.checks
            if not c["passed"] and not c["informational"]
        )

    def as_dict(self) -> dict[str, Any]:
        return {"passed": self.passed, "checks": self.checks}


@dataclass
class GateInput:
    root: Path
    base_commit: str
    workflow: str
    write_paths: list[str]
    expected_outputs: list[str]
    criteria: list[AcceptanceCriterion]
    sandbox: SandboxClient
    # What already failed before DevForce changed anything: {suite: {"state": ..., "failed": [test names]}}
    baseline: dict[str, Any] = field(default_factory=dict)


def baseline_of(results: list[SuiteResult]) -> dict[str, Any]:
    return {
        r.suite: {"state": str(r.state), "failed": [c["name"] for c in r.cases if c["state"] == "failed"]}
        for r in results
        if r.state != TestState.PASSED
    }


def _only_old_failures(gate: GateInput, result: SuiteResult) -> bool:
    before = gate.baseline.get(result.suite)
    if not before or result.state == TestState.PASSED:
        return False
    if before["state"] != TestState.FAILED:
        return result.state == before["state"]
    failed = {c["name"] for c in result.cases if c["state"] == "failed"}
    return bool(failed) and failed <= set(before["failed"])


def check_changes(gate: GateInput, evidence: Evidence) -> list[str]:
    changed = ProjectRepo.changed_files(gate.root, gate.base_commit)
    evidence.add("The task changed files", bool(changed), ", ".join(changed[:60]) or "Nothing was changed.")
    protected = [f for f in changed if PROTECTED.match_file(f)]
    evidence.add("No protected file was touched", not protected, ", ".join(protected))
    secrets, markers = [], []
    for name in changed:
        path = gate.root / name
        if not path.is_file() or path.is_symlink() or path.stat().st_size > 2_000_000:
            continue
        text = path.read_bytes().decode(errors="replace")
        secrets += [f"{name}:{line} ({kind})" for kind, line in find_secrets(text)]
        if re.search(r"^(<{7}|>{7}) ", text, re.M):
            markers.append(name)
    evidence.add("No secrets in the changes", not secrets, ", ".join(secrets))
    evidence.add("No unresolved merge conflicts", not markers, ", ".join(markers))
    return changed


def check_outputs(gate: GateInput, evidence: Evidence) -> None:
    missing = []
    for item in gate.expected_outputs:
        if any(c in item for c in "*?["):
            tracked = [p.relative_to(gate.root).as_posix() for p in gate.root.rglob("*") if p.is_file()]
            if not any(matches([item], t) for t in tracked):
                missing.append(item)
        elif not (gate.root / item).exists():
            missing.append(item)
    if gate.expected_outputs:
        evidence.add("Expected files exist", not missing, f"Missing: {', '.join(missing)}" if missing else "")


def run_suites(gate: GateInput, evidence: Evidence, *, required: bool) -> list[SuiteResult]:
    results = [run_suite(gate.sandbox, gate.root, suite) for suite in detect_suites(gate.root)]
    evidence.suites += results
    for result in results:
        if _only_old_failures(gate, result):
            note = "The same problems existed before this project started.\n" + result.describe()
            evidence.add(f"Tests {result.suite}", False, note, informational=True)
        else:
            evidence.add(f"Tests {result.suite}", result.state == TestState.PASSED, result.describe())
    if not results and required:
        evidence.add("Tests exist", False, "not_executed: no test suite was found.")
    return results


def check_code(gate: GateInput, evidence: Evidence, changed: list[str], *, tests_required: bool) -> None:
    python = [f for f in changed if f.endswith(".py") and (gate.root / f).is_file()]
    if python:
        _command(gate, evidence, "Python has no syntax errors or undefined names",
                 ["ruff", "check", "--isolated", "--select", "E9,F63,F7,F82", *python[:50]])  # fmt: skip
        _type_check(gate, evidence, python)
    if any("alembic" in f or "migrations/" in f for f in changed):
        _check_migrations(gate, evidence)
    for folder in sorted({p for f in changed if (p := _folder_with(gate.root, f, "package.json"))}):
        _check_frontend(gate, evidence, folder)
    run_suites(gate, evidence, required=tests_required and bool(python))


def _command(gate: GateInput, evidence: Evidence, name: str, argv: list[str], *, cwd: str = ".", informational: bool = False,
             **options: Any) -> bool:  # fmt: skip
    try:
        result = gate.sandbox.execute(
            ExecSpec(argv=argv, cwd=cwd, timeout_seconds=options.pop("timeout", 240), **options), gate.root
        )
    except SandboxRejected as error:
        evidence.add(name, False, str(error), informational=informational)
        return False
    evidence.add(
        name,
        result.ok,
        "" if result.ok else (result.stdout + result.stderr)[-5000:],
        informational=informational,
    )
    return result.ok


def _type_check(gate: GateInput, evidence: Evidence, python: list[str]) -> None:
    folders: dict[str, list[str]] = {}
    for file in python:
        home = (
            _folder_with(gate.root, file, "requirements.txt")
            or _folder_with(gate.root, file, "pyproject.toml")
            or "."
        )
        if "/tests/" not in f"/{file}" and "alembic/" not in file and "migrations/" not in file:
            folders.setdefault(home, []).append(
                str(PurePosixPath(file).relative_to(home) if home != "." else file)
            )
    for folder, files in folders.items():
        try:
            deps = dependencies(gate.sandbox, gate.root, folder, "python")
        except (DependencyFailure, SandboxRejected) as error:
            evidence.add(f"Dependencies of {folder} install", False, str(error))
            continue
        # In a repository that existed before, type errors may be old, so they only inform.
        _command(
            gate, evidence, f"Type check in {folder}",
            ["mypy", "--ignore-missing-imports", "--follow-imports=silent", "--namespace-packages", "--explicit-package-bases",
             "--cache-dir=/dev/null", "--no-error-summary", *files[:50]],
            cwd=folder, python_deps=deps, informational=gate.workflow != WorkflowType.NEW_APP,
        )  # fmt: skip


def _check_migrations(gate: GateInput, evidence: Evidence) -> None:
    for ini in sorted(gate.root.rglob("alembic.ini")):
        if "node_modules" in ini.parts or ini.is_symlink():
            continue
        folder = ini.parent.relative_to(gate.root).as_posix()
        script = (
            "import subprocess,sys\n"
            "for step in (['upgrade','head'],['downgrade','base'],['upgrade','head']):\n"
            "    r=subprocess.run(['alembic',*step],capture_output=True,text=True)\n"
            "    print('alembic',*step,'->',r.returncode)\n"
            "    if r.returncode: print(r.stdout[-3000:],r.stderr[-3000:]); sys.exit(1)\n"
        )
        try:
            deps = dependencies(gate.sandbox, gate.root, folder, "python")
        except (DependencyFailure, SandboxRejected) as error:
            evidence.add(f"Dependencies of {folder} install", False, str(error))
            continue
        _command(gate, evidence, f"Migrations in {folder} run up, down and up again on PostgreSQL",
                 ["with-postgres", "python", "-c", script], cwd=folder, python_deps=deps)  # fmt: skip


def _check_frontend(gate: GateInput, evidence: Evidence, folder: str) -> None:
    try:
        manifest = json.loads((gate.root / folder / "package.json").read_text())
        scripts = manifest.get("scripts", {})
        deps = dependencies(gate.sandbox, gate.root, folder, "node")
    except (ValueError, AttributeError, DependencyFailure, SandboxRejected) as error:
        evidence.add(f"Dependencies of {folder} install", False, str(error))
        return
    options: dict[str, Any] = {"cwd": folder, "profile": "node", "node_deps": deps, "node_dir": folder}
    if (gate.root / folder / "tsconfig.json").is_file():
        _command(
            gate, evidence, f"Type check in {folder}", ["npx", "--no-install", "tsc", "--noEmit"], **options
        )
    if "build" in scripts:
        _command(
            gate, evidence, f"Production build in {folder}", ["npm", "run", "build"], timeout=600, **options
        )


def _folder_with(root: Path, file: str, name: str) -> str | None:
    for parent in PurePosixPath(file).parents:
        if (root / parent / name).is_file():
            return str(parent)
    return None


def check_criteria(gate: GateInput, evidence: Evidence, suites: list[SuiteResult] | None) -> None:
    """Command and file criteria always; test criteria only once QA has written the tests."""
    for criterion in gate.criteria:
        name = f"{criterion.id}: {criterion.text[:160]}"
        if criterion.check == "file_exists":
            try:
                check_relative_path(criterion.target)
                evidence.add(name, (gate.root / criterion.target).exists(), criterion.target)
            except CommandRejected as error:
                evidence.add(name, False, str(error))
        elif criterion.check == "command":
            argv, cwd = _criterion_command(gate, criterion.target)
            try:
                check_command(argv)
                deps = (
                    dependencies(gate.sandbox, gate.root, cwd, "python")
                    if (gate.root / cwd / "requirements.txt").is_file()
                    else None
                )
                _command(gate, evidence, name, argv, cwd=cwd, python_deps=deps)
            except (CommandRejected, DependencyFailure) as error:
                evidence.add(name, False, f"`{criterion.target}`: {error}")
        elif criterion.check == "test" and suites is not None:
            wanted = _normal(criterion.target)
            hits = [c for s in suites for c in s.cases if wanted in _normal(c["name"])]
            good = [c for c in hits if c["state"] == "passed"]
            detail = (
                f"{len(good)} of {len(hits)} matching tests passed"
                if hits
                else f"No test name contains '{criterion.target}'."
            )
            evidence.add(name, bool(hits) and len(good) == len(hits), detail)


def _normal(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _criterion_command(gate: GateInput, target: str) -> tuple[list[str], str]:
    """`cd backend && pytest` is a natural way to write it, so a leading cd is understood."""
    cwd = "."
    if match := re.match(r"cd\s+(\S+)\s*&&\s*(.+)$", target):
        cwd, target = match.group(1).rstrip("/"), match.group(2)
    try:
        return shlex.split(target), cwd
    except ValueError:
        return [target], cwd


def check_reproduction(gate: GateInput, evidence: Evidence, payload: dict[str, Any]) -> None:
    """Here a failing test is the goal: it shows the bug."""
    evidence.add("The bug was reproduced", bool(payload["reproduced"]), payload["summary"])
    if not payload["reproduced"]:
        return
    results = [run_suite(gate.sandbox, gate.root, s) for s in detect_suites(gate.root)]
    evidence.suites += results
    cases = [c for r in results for c in r.cases]
    evidence.add("At least one failing test is named", bool(payload["failing_tests"]), "")
    for test in payload["failing_tests"]:
        states = [c["state"] for c in cases if _normal(test.split("::")[-1]) in _normal(c["name"])]
        found = f"found: {', '.join(states)}" if states else "it did not run"
        evidence.add(f"{test} runs and fails", "failed" in states, found)


def check_deployment(gate: GateInput, evidence: Evidence, payload: dict[str, Any]) -> None:
    for compose in gate.root.glob("docker-compose*.yml"):
        try:
            document = yaml.safe_load(compose.read_text())
            services = document["services"]
            risky = [
                n
                for n, s in services.items()
                if s.get("privileged") or "docker.sock" in str(s.get("volumes"))
            ]
            evidence.add(
                f"{compose.name} is valid and safe",
                not risky,
                f"Privileged access in: {', '.join(risky)}" if risky else "",
            )
        except (yaml.YAMLError, KeyError, TypeError, AttributeError) as error:
            evidence.add(f"{compose.name} is valid and safe", False, str(error))
    try:
        result = gate.sandbox.image(
            ImageSpec(
                dockerfile=payload["dockerfile"], context=payload["build_context"], port=payload["port"],
                health_path=payload["health_path"], env=payload["environment"], with_postgres=payload["needs_postgres"],
            ),
            gate.root,
        )  # fmt: skip
    except SandboxRejected as error:
        evidence.add("The image builds", False, str(error))
        return
    evidence.add("The image builds", result.built, "" if result.built else result.output)
    if result.built:
        evidence.add(
            "The health check answers",
            result.healthy,
            f"Status {result.status_code}. {'' if result.healthy else result.output}",
        )


_ENDPOINT = re.compile(r"`?\b(GET|POST|PUT|PATCH|DELETE)\s+(/[A-Za-z0-9_\-/{}.:]*)")
_SETTING = re.compile(r"`([A-Z][A-Z0-9]*_[A-Z0-9_]+)`")


def check_documentation(gate: GateInput, evidence: Evidence, payload: dict[str, Any]) -> None:
    documents = [d for d in payload["documents"] if (gate.root / d).is_file()]
    missing = sorted(set(payload["documents"]) - set(documents))
    evidence.add("Named documents exist", not missing, f"Missing: {', '.join(missing)}" if missing else "")
    code = _source_text(gate.root)
    routes, settings = set(), set()
    for document in documents:
        text = (gate.root / document).read_text(errors="replace")
        routes |= {f"{m} {p.rstrip('.:')}" for m, p in _ENDPOINT.findall(text)}
        settings |= set(_SETTING.findall(text))
    unknown = [r for r in sorted(routes) if not _route_exists(r.split(" ", 1)[1], code)]
    evidence.add(
        "Documented endpoints exist in the code",
        not unknown,
        f"Not found: {', '.join(unknown)}" if unknown else f"{len(routes)} checked",
    )
    absent = [s for s in sorted(settings) if s not in code]
    evidence.add(
        "Documented settings exist in the code",
        not absent,
        f"Not found: {', '.join(absent)}" if absent else f"{len(settings)} checked",
    )


def _source_text(root: Path) -> str:
    parts = []
    skip = {".git", "node_modules", ".next", "docs", "__pycache__"}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if skip & set(relative.parts) or path.suffix == ".md" or not path.is_file() or path.is_symlink():
            continue
        if path.stat().st_size < 400_000:
            parts.append(path.read_bytes().decode(errors="replace"))
    return "\n".join(parts)


def _route_exists(route: str, code: str) -> bool:
    """Every fixed part of the path must appear in a string in the code. Prefixes are often declared apart."""
    parts = [p for p in route.strip("/").split("/") if p and not p.startswith(("{", ":"))]
    return all(re.search(rf"[\"'`/]{re.escape(part)}\b", code) for part in parts)


def check_security(evidence: Evidence, payload: dict[str, Any], scans: dict[str, Any], root: Path) -> None:
    for name in ("bandit", "semgrep", "secrets"):
        ran = scans.get(name, {}).get("ran", False)
        evidence.add(f"Scanner {name} ran", ran, scans.get(name, {}).get("error", ""))
    for name, scan in scans.items():
        if name.startswith("dependencies:") and not scan["ran"]:
            evidence.add(
                f"Audit of {name.partition(':')[2]}",
                False,
                f"Not executed: {scan['error']}",
                informational=True,
            )
    secrets = scans.get("secrets", {}).get("findings", [])
    evidence.add("No secrets in the repository", not secrets, json.dumps(secrets)[:2000] if secrets else "")
    blocking = [f for f in payload["findings"] if f["severity"] in ("critical", "major")]
    evidence.add("No critical or major security finding", not blocking, _findings_text(blocking))


def _findings_text(findings: list[dict[str, Any]]) -> str:
    return "\n\n".join(
        f"[{f['severity']}] {f['file']}:{f['line']} {f['title']}\n{f['detail']}\nSuggested: {f['suggestion']}"
        for f in findings
    )


def findings_text(findings: list[dict[str, Any]]) -> str:
    return _findings_text(findings)


def python_suites(root: Path) -> list[Suite]:
    return [s for s in detect_suites(root) if s.kind == "python"]
