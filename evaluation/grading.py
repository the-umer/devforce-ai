"""Grades a finished code base. Agents never see any of this: neither the tests nor the changes made to their code."""

from __future__ import annotations

import ast
import json
import re
import shutil
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict

from database.models.enums import AgentKey, TestState, WorkflowType
from sandbox.execution.client import SandboxClient, SandboxRejected
from sandbox.execution.protocol import ExecSpec
from tools.testing.suites import DependencyFailure, Suite, SuiteResult, dependencies, detect_suites, run_suite

ROOT = Path(__file__).parent
HIDDEN = "hidden_tests"
_IGNORED = shutil.ignore_patterns(".git", "node_modules", "__pycache__", ".next")


class Pattern(BaseModel):
    name: str
    pattern: str


class Benchmark(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    title: str
    type: str
    workflow: WorkflowType
    request: str
    hidden_tests_folder: str
    expected_agents: list[AgentKey]
    requirements: list[Pattern] = []
    needs_frontend: bool = False

    @property
    def folder(self) -> Path:
        return ROOT / "benchmarks" / self.key

    @property
    def repo(self) -> Path | None:
        return self.folder / "repo" if (self.folder / "repo").is_dir() else None


class Defect(BaseModel):
    file: str
    line: int
    what: str


class ReviewCase(BaseModel):
    key: str
    defects: list[Defect]

    @property
    def folder(self) -> Path:
        return ROOT / "review_cases" / self.key


def load_benchmarks(keys: list[str] | None = None) -> list[Benchmark]:
    folders = sorted(p.parent for p in (ROOT / "benchmarks").glob("*/benchmark.yaml"))
    found = [Benchmark(key=f.name, **yaml.safe_load((f / "benchmark.yaml").read_text())) for f in folders]
    if keys and (unknown := set(keys) - {b.key for b in found}):
        raise ValueError(f"unknown benchmarks: {', '.join(sorted(unknown))}")
    return [b for b in found if not keys or b.key in keys]


def load_review_cases() -> list[ReviewCase]:
    files = sorted((ROOT / "review_cases").glob("*/case.yaml"))
    return [ReviewCase(key=f.parent.name, **yaml.safe_load(f.read_text())) for f in files]


@contextmanager
def _copy(source: Path) -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="devforce-grading-") as folder:
        target = Path(folder) / "code"
        shutil.copytree(source, target, ignore=_IGNORED, symlinks=True)
        yield target


# --- Does it work? -----------------------------------------------------------------


def run_hidden_tests(sandbox: SandboxClient, code: Path, benchmark: Benchmark) -> SuiteResult:
    with _copy(code) as root:
        folder = root / benchmark.hidden_tests_folder
        if not folder.is_dir():
            missing = f"The project has no folder '{benchmark.hidden_tests_folder}'."
            return SuiteResult("hidden", TestState.NOT_EXECUTED, output=missing)
        shutil.rmtree(folder / HIDDEN, ignore_errors=True)
        shutil.copytree(benchmark.folder / HIDDEN, folder / HIDDEN)
        return run_suite(sandbox, root, Suite("python", benchmark.hidden_tests_folder), paths=[HIDDEN])


def build_frontend(sandbox: SandboxClient, code: Path) -> tuple[bool, str]:
    with _copy(code) as root:
        manifests = [p for p in root.rglob("package.json") if "node_modules" not in p.parts]
        for manifest in manifests:
            if "build" not in json.loads(manifest.read_text()).get("scripts", {}):
                continue
            folder = manifest.parent.relative_to(root).as_posix()
            try:
                deps = dependencies(sandbox, root, folder, "node")
                result = sandbox.execute(
                    ExecSpec(argv=["npm", "run", "build"], cwd=folder, profile="node", node_deps=deps,
                             node_dir=folder, timeout_seconds=600), root,
                )  # fmt: skip
            except (DependencyFailure, SandboxRejected) as error:
                return False, str(error)
            return result.ok, (result.stdout + result.stderr)[-3000:]
    return False, "There is no package.json with a build script."


def matched_requirements(benchmark: Benchmark, spec: dict[str, Any]) -> dict[str, bool]:
    """Which of the wishes in the request can be found again in the written requirements."""
    lines = [r["text"] for part in ("functional", "non_functional") for r in spec.get(part, [])]
    for story in spec.get("user_stories", []):
        lines += [json.dumps(story, ensure_ascii=False)]
    text = "\n".join(lines)
    return {r.name: bool(re.search(r.pattern, text, re.IGNORECASE)) for r in benchmark.requirements}


# --- Would its own tests notice a mistake? --------------------------------------------


_SWAP: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Lt: ast.GtE, ast.GtE: ast.Lt, ast.Gt: ast.LtE, ast.LtE: ast.Gt,
    ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.In: ast.NotIn, ast.NotIn: ast.In,
}  # fmt: skip


@dataclass
class MutationResult:
    caught: int = 0
    missed: list[str] = field(default_factory=list)
    reason: str = ""

    @property
    def total(self) -> int:
        return self.caught + len(self.missed)


def mutations(source: str) -> list[tuple[int, str]]:
    """Copies of the code with one deliberate mistake each: a reversed comparison or a changed condition."""
    points: list[tuple[int, Callable[[ast.AST], None]]] = []
    tree = ast.parse(source)
    nodes = list(ast.walk(tree))
    for index, node in enumerate(nodes):
        if isinstance(node, ast.Compare) and type(node.ops[0]) in _SWAP:
            points.append((index, _swap))
        elif isinstance(node, ast.BoolOp):
            points.append((index, _and_or))
        elif isinstance(node, ast.If) and not isinstance(node.test, ast.Compare | ast.BoolOp):
            points.append((index, _never))
    changed = []
    for index, change in points:
        copy = ast.parse(source)
        node = list(ast.walk(copy))[index]
        change(node)
        changed.append((node.lineno, ast.unparse(ast.fix_missing_locations(copy))))  # type: ignore[attr-defined]
    return sorted(changed, key=lambda c: c[0])


def _swap(node: ast.AST) -> None:
    assert isinstance(node, ast.Compare)
    node.ops[0] = _SWAP[type(node.ops[0])]()


def _and_or(node: ast.AST) -> None:
    assert isinstance(node, ast.BoolOp)
    node.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()


def _never(node: ast.AST) -> None:
    assert isinstance(node, ast.If)
    node.test = ast.Constant(False)


def mutation_check(sandbox: SandboxClient, code: Path, *, limit: int = 10) -> MutationResult:
    """Plants mistakes, one at a time, and counts how many the project's own tests notice."""
    result = MutationResult()
    with _copy(code) as root:
        suites = [s for s in detect_suites(root) if s.kind == "python"]
        if not suites:
            return MutationResult(reason="The project has no Python tests.")
        if any(run_suite(sandbox, root, s).state != TestState.PASSED for s in suites):
            return MutationResult(reason="The project's own tests do not pass, so they cannot be judged.")
        candidates = []
        for file in sorted(root.rglob("*.py")):
            relative = file.relative_to(root)
            if any(p.startswith(("test", "alembic", "migrations", ".")) for p in relative.parts) or (
                file.name == "conftest.py"
            ):
                continue
            candidates += [(relative, line, text) for line, text in mutations(file.read_text())]
        # Spread over the whole code base, the same choice every time.
        step = max(1, len(candidates) / limit)
        chosen = [candidates[int(i * step)] for i in range(min(limit, len(candidates)))]
        for relative, line, text in chosen:
            original = (root / relative).read_text()
            (root / relative).write_text(text)
            noticed = any(run_suite(sandbox, root, s).state == TestState.FAILED for s in suites)
            (root / relative).write_text(original)
            if noticed:
                result.caught += 1
            else:
                result.missed.append(f"{relative}:{line}")
    if not result.total:
        result.reason = "There was no comparison or condition to change."
    return result


# --- Does the reviewer find planted defects? --------------------------------------------


@dataclass(frozen=True)
class ReviewScore:
    case: str
    found: int
    planted: int
    false_alarm: bool
    decision: Literal["approved", "rejected", "none"]


def score_review(case: ReviewCase, report: dict[str, Any] | None) -> ReviewScore:
    """A defect counts as found if a critical or major finding points within five lines of it."""
    if report is None:
        return ReviewScore(case.key, 0, len(case.defects), False, "none")
    serious = [f for f in report["findings"] if f["severity"] != "minor"]
    found = sum(
        any(f["file"] == d.file and abs(f["line"] - d.line) <= 5 for f in serious) for d in case.defects
    )
    alarm = not case.defects and (bool(serious) or report["decision"] == "rejected")
    return ReviewScore(case.key, found, len(case.defects), alarm, report["decision"])
