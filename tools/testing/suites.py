"""Finds and runs a project's test suites, and reads the results from the report files.

A suite counts as passed only if the runner wrote a report, the report contains at
least one executed test, none failed, and the runner's exit code agrees.
"""

from __future__ import annotations

import json
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from database.models.enums import TestState
from sandbox.execution.client import SandboxClient, SandboxRejected, SandboxUnavailable, unpack
from sandbox.execution.protocol import ExecSpec, InstallSpec

_SKIP = {"node_modules", ".git", ".next", ".venv", "venv", "__pycache__", "dist", "build"}
_PYTHON_MANIFESTS = ("requirements.txt", "pyproject.toml", "pytest.ini", "setup.py", "setup.cfg", "tox.ini")
JUNIT, COVERAGE, JEST = ".devforce-junit.xml", ".devforce-coverage.json", ".devforce-jest.json"


@dataclass(frozen=True)
class Suite:
    kind: str  # python | node
    folder: str  # relative to the repository root
    runner: str = "pytest"

    @property
    def name(self) -> str:
        return f"{self.runner}:{self.folder}"


@dataclass
class SuiteResult:
    suite: str
    state: TestState
    total: int = 0
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    coverage_percent: float | None = None
    cases: list[dict[str, str]] = field(default_factory=list)
    output: str = ""
    duration_ms: int = 0

    def describe(self) -> str:
        head = f"{self.suite}: {self.state.value} ({self.passed} passed, {self.failed} failed, {self.skipped} skipped)"
        failures = [f"\n--- {c['name']}\n{c['message']}" for c in self.cases if c["state"] == "failed"]
        body = "".join(failures[:15])
        if self.state in (TestState.NOT_EXECUTED, TestState.BLOCKED) or (
            self.state == TestState.FAILED and not failures
        ):
            body += f"\n{self.output[-4000:]}"
        return head + body


def _walk(root: Path, depth: int = 5):
    for folder, dirs, files in os.walk(root):
        relative = Path(folder).relative_to(root)
        dirs[:] = sorted(d for d in dirs if d not in _SKIP) if len(relative.parts) < depth else []
        yield Path(folder), files


def detect_suites(root: Path) -> list[Suite]:
    python: set[str] = set()
    node: list[Suite] = []
    for folder, files in _walk(root):
        if any(f.endswith(".py") and (f.startswith("test_") or f.endswith("_test.py")) for f in files):
            home = folder
            while home != root and not any((home / m).exists() for m in _PYTHON_MANIFESTS):
                home = home.parent
            python.add(home.relative_to(root).as_posix())
        if "package.json" in files:
            runner = _node_runner(folder / "package.json")
            if runner:
                node.append(Suite("node", folder.relative_to(root).as_posix(), runner))
    return [Suite("python", f) for f in sorted(python)] + node


def _node_runner(manifest: Path) -> str | None:
    try:
        data = json.loads(manifest.read_text())
        script = data.get("scripts", {}).get("test", "")
        packages = data.get("dependencies", {}) | data.get("devDependencies", {})
    except (ValueError, AttributeError, TypeError):
        return None
    for name in ("vitest", "jest"):
        if name in packages and name in script:
            return name
    return "node-test" if "node --test" in script else None


class DependencyFailure(RuntimeError):
    pass


def dependencies(sandbox: SandboxClient, root: Path, folder: str, kind: str) -> str | None:
    """Install what the manifest in `folder` names. Returns the ID of the dependency volume, if one is needed."""
    location = root / folder
    manifest = "requirements.txt" if kind == "python" else "package.json"
    if not (location / manifest).is_file():
        return None
    result = sandbox.install(InstallSpec(ecosystem="python" if kind == "python" else "node"), location)
    if not result.ok:
        raise DependencyFailure(
            f"Dependencies in {folder}/{manifest} could not be installed.\n{result.output[-3000:]}"
        )
    if result.lockfile and not (location / "package-lock.json").exists():
        (location / "package-lock.json").write_text(result.lockfile)
    return result.deps_id


def run_suite(
    sandbox: SandboxClient, root: Path, suite: Suite, *, paths: list[str] | None = None, name_filter: str = ""
) -> SuiteResult:
    try:
        deps = dependencies(sandbox, root, suite.folder, suite.kind)
        result = sandbox.execute(_spec(suite, deps, paths or [], name_filter), root)
    except SandboxUnavailable as error:
        return SuiteResult(suite.name, TestState.BLOCKED, output=str(error))
    except (DependencyFailure, SandboxRejected) as error:
        return SuiteResult(suite.name, TestState.BLOCKED, output=str(error))
    files = unpack(result.collected_tar_b64)
    base = PurePosixPath(suite.folder)
    output = (result.stdout + "\n" + result.stderr).strip()
    if result.timed_out:
        output += "\nThe test run was stopped because it took too long."
    outcome = SuiteResult(
        suite.name, TestState.NOT_EXECUTED, output=output[-20000:], duration_ms=result.duration_ms
    )
    try:
        if suite.runner == "jest":
            _read_jest(files.get(str(base / JEST)), outcome)
        else:
            _read_junit(files.get(str(base / JUNIT)), outcome)
    except (ET.ParseError, ValueError, KeyError) as error:
        outcome.output += f"\nThe report file could not be read: {error}"
        return outcome
    executed = outcome.passed + outcome.failed
    if outcome.failed or (executed and not result.ok):
        outcome.state = TestState.FAILED
    elif executed:
        outcome.state = TestState.PASSED
    if raw := files.get(str(base / COVERAGE)):
        try:
            outcome.coverage_percent = round(float(json.loads(raw)["totals"]["percent_covered"]), 1)
        except (ValueError, KeyError):
            pass
    return outcome


def _spec(suite: Suite, deps: str | None, paths: list[str], name_filter: str) -> ExecSpec:
    prefix = PurePosixPath(suite.folder)
    collect = [str(prefix / n) for n in (JUNIT, COVERAGE, JEST)]
    if suite.kind == "python":
        argv = [
            "with-postgres", "python", "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={JUNIT}",
            "--cov=.", f"--cov-report=json:{COVERAGE}", *(["-k", name_filter] if name_filter else []), *paths,
        ]  # fmt: skip
        return ExecSpec(argv=argv, cwd=suite.folder, timeout_seconds=300, collect=collect, python_deps=deps)
    if suite.runner == "vitest":
        argv = ["npx", "--no-install", "vitest", "run", "--reporter=junit", f"--outputFile={JUNIT}"]
        argv += ["-t", name_filter] if name_filter else []
    elif suite.runner == "jest":
        argv = ["npx", "--no-install", "jest", "--json", f"--outputFile={JEST}"]
        argv += ["-t", name_filter] if name_filter else []
    else:
        argv = ["node", "--test", "--test-reporter=junit", f"--test-reporter-destination={JUNIT}"]
        argv += [f"--test-name-pattern={name_filter}"] if name_filter else []
    return ExecSpec(
        argv=[*argv, *paths], cwd=suite.folder, profile="node", timeout_seconds=300, collect=collect,
        node_deps=deps, node_dir=suite.folder,
    )  # fmt: skip


def _read_junit(raw: bytes | None, outcome: SuiteResult) -> None:
    if raw is None:
        return
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise ValueError("unexpected document type")
    for case in ET.fromstring(raw).iter("testcase"):  # noqa: S314 - entities are refused above
        problem = case.find("failure")
        problem = case.find("error") if problem is None else problem
        name = f"{case.get('classname', '')}::{case.get('name', '')}".strip(":")
        if problem is not None:
            message = f"{problem.get('message', '')}\n{problem.text or ''}".strip()[-3000:]
            outcome.cases.append({"name": name, "state": "failed", "message": message})
            outcome.failed += 1
        elif case.find("skipped") is not None:
            outcome.cases.append({"name": name, "state": "skipped", "message": ""})
            outcome.skipped += 1
        else:
            outcome.cases.append({"name": name, "state": "passed", "message": ""})
            outcome.passed += 1
    outcome.total = outcome.passed + outcome.failed + outcome.skipped


def _read_jest(raw: bytes | None, outcome: SuiteResult) -> None:
    if raw is None:
        return
    for file in json.loads(raw)["testResults"]:
        for case in file["assertionResults"]:
            state = {"passed": "passed", "failed": "failed"}.get(case["status"], "skipped")
            message = "\n".join(case.get("failureMessages", []))[-3000:]
            outcome.cases.append({"name": case["fullName"], "state": state, "message": message})
            setattr(outcome, state, getattr(outcome, state) + 1)
        if file["status"] == "failed" and not file["assertionResults"]:
            outcome.cases.append(
                {"name": file["name"], "state": "failed", "message": file.get("message", "")[-3000:]}
            )
            outcome.failed += 1
    outcome.total = outcome.passed + outcome.failed + outcome.skipped
