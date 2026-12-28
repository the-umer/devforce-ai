"""Measures the agents on the benchmark projects: python -m evaluation.run

This uses real models and spends real money, so it asks first. The numbers come only from
what the platform recorded and from grading that the agents never see.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agents.llm.registry import ModelKind, model_ref
from backend.config import get_settings
from evaluation.grading import ROOT, Benchmark, load_benchmarks, load_review_cases
from evaluation.harness import ProjectResult, evaluation_owner, run_benchmark, run_review_cases
from evaluation.measures import compute
from monitoring.logging import configure_logging
from orchestration.worker import Worker

RESULTS = ROOT / "results"


def evaluate(
    benchmarks: list[Benchmark], *, review_cases: bool, budget_usd: float, minutes: float, parallel: int, folder: Path
) -> Path:  # fmt: skip
    owner = evaluation_owner()
    started = datetime.now(UTC)
    worker = Worker()
    threads = worker.start()
    results: list[ProjectResult] = []
    failures: dict[str, str] = {}
    review = None
    try:
        with ThreadPoolExecutor(parallel) as pool:
            running = {
                b.key: pool.submit(run_benchmark, owner, b, budget_usd=budget_usd, minutes=minutes)
                for b in benchmarks
            }
            for key, future in running.items():
                try:
                    results.append(future.result())
                except Exception as error:  # one broken run must not lose the others
                    failures[key] = f"{type(error).__name__}: {error}"
        if review_cases:
            try:
                review = run_review_cases(owner, load_review_cases(), budget_usd=budget_usd)
            except Exception as error:
                failures["review_cases"] = f"{type(error).__name__}: {error}"
    finally:
        worker.stopping.set()
        for thread in threads:
            thread.join(timeout=20)

    scripted = bool(get_settings().scripted_scenario)
    used = sorted({m for r in results for m in r.models})
    report: dict[str, Any] = {
        "kind": "rehearsal" if scripted else "benchmark",
        "note": "The agents' replies came from a script. This shows that the evaluation works and says nothing about "
        "how good the agents are." if scripted else "Measured with real models.",
        "started_at": started.isoformat(timespec="seconds"),
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "models_configured": {kind.value: model_ref(kind) for kind in ModelKind},
        "models_used": used,
        "effort": get_settings().model_effort,
        "limits": {"budget_usd_per_project": budget_usd, "minutes_per_project": minutes},
        "measures": compute(results, review),
        "projects": [asdict(r) for r in results],
        "reviewer": review,
        "could_not_be_run": failures,
    }  # fmt: skip
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{report['kind']}-{started:%Y%m%d-%H%M%S}.json"
    target.write_text(json.dumps(report, indent=2) + "\n")
    target.with_suffix(".md").write_text(as_markdown(report))
    return target


def as_markdown(report: dict[str, Any]) -> str:
    lines = [f"# {report['kind'].capitalize()}, {report['started_at'][:10]}", "", report["note"], ""]
    lines += [
        f"Models: {', '.join(report['models_used']) or 'none answered'}. Effort: {report['effort']}.",
        "",
    ]
    lines += ["| Measure | Result | Based on | Meaning |", "|---|---|---|---|"]
    for name, m in report["measures"].items():
        value = "not measured" if m["value"] is None else f"{m['value']} {m['unit']}"
        lines.append(f"| {name.replace('_', ' ').capitalize()} | {value} | {m['count']} | {m['note']} |")
    lines += [
        "",
        "| Project | Type | Ended as | Hidden tests | Minutes | Cost |",
        "|---|---|---|---|---|---|",
    ]
    for r in report["projects"]:
        hidden = f"{r['hidden_tests'].get('passed', 0)} of {r['hidden_tests'].get('total', 0)}"
        lines.append(
            f"| {r['benchmark']} | {r['type']} | {r['status']} | {hidden} | {r['seconds'] / 60:.1f} | ${r['cost_usd']:.2f} |"
        )
    lines += [f"\nCould not be run: {k} ({v})" for k, v in report["could_not_be_run"].items()]
    return "\n".join(lines) + "\n"


def main() -> int:
    configure_logging()
    options = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    options.add_argument("--only", nargs="+", metavar="NAME", help="benchmarks to run, by folder name")
    options.add_argument("--no-review-cases", action="store_true")
    options.add_argument("--budget", type=float, default=5.0, help="most to spend per project, in dollars")
    options.add_argument("--minutes", type=float, default=90, help="longest time per project")
    options.add_argument("--parallel", type=int, default=2, help="projects at the same time")
    options.add_argument("--yes", action="store_true", help="do not ask before spending money")
    options.add_argument(
        "--rehearsal", action="store_true", help="allow scripted replies; never counts as a benchmark"
    )
    options.add_argument("--folder", type=Path, default=RESULTS, help="where the reports go")
    args = options.parse_args()
    # Better to find out now than after the money is spent.
    args.folder.mkdir(parents=True, exist_ok=True)
    if not os.access(args.folder, os.W_OK):
        print(f"Reports cannot be written to {args.folder}.", file=sys.stderr)
        return 2

    settings = get_settings()
    if settings.scripted_scenario and not args.rehearsal:
        print(
            "SCRIPTED_SCENARIO is set, so no model would be measured. Unset it, or use --rehearsal.",
            file=sys.stderr,
        )
        return 2
    try:
        benchmarks = load_benchmarks(args.only)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    most = args.budget * (len(benchmarks) + (not args.no_review_cases))
    print(f"{len(benchmarks)} projects, at most ${most:.2f} of model spending.")
    if not settings.scripted_scenario and not args.yes and input("Start? [y/N] ").strip().lower() != "y":
        return 1
    target = evaluate(
        benchmarks, review_cases=not args.no_review_cases, budget_usd=args.budget, minutes=args.minutes,
        parallel=args.parallel, folder=args.folder,
    )  # fmt: skip
    print(target.with_suffix(".md").read_text())
    print(f"Saved as {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
