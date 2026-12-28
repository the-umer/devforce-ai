"""The twelve measures, computed from raw counts. A measure without data says so instead of showing a number."""

from __future__ import annotations

from statistics import mean
from typing import Any

from evaluation.harness import ProjectResult


def _share(part: int, whole: int, note: str) -> dict[str, Any]:
    if not whole:
        return {"value": None, "unit": "%", "count": "0 of 0", "note": f"Not measured: {note}"}
    return {"value": round(100 * part / whole, 1), "unit": "%", "count": f"{part} of {whole}", "note": note}


def compute(results: list[ProjectResult], review: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    wishes = [found for r in results for found in r.requirements.values()]
    expected = {(r.benchmark, a) for r in results for a in r.expected_agents}
    assigned = {(r.benchmark, a) for r in results for a in r.assigned_agents}
    hidden_passed = sum(r.hidden_tests.get("passed", 0) for r in results)
    # A project that delivered nothing has no test count of its own, so it is named in the note.
    nothing = [r.benchmark for r in results if not r.hidden_tests.get("total")]
    hidden_total = sum(r.hidden_tests.get("total", 0) for r in results)
    succeeded = sum(r.tasks_succeeded for r in results)
    cost = sum(r.cost_usd for r in results)
    finished = [r for r in results if r.status == "completed"]
    findings = {
        level: sum(r.security_findings.get(level, 0) for r in results)
        for level in ("critical", "major", "minor")
    }
    review = review or {"found": 0, "planted": 0, "false_alarms": 0, "without_result": 0}
    return {
        "task_completion_rate": _share(
            succeeded, sum(r.tasks for r in results), "tasks that passed all their checks"
        ),
        "requirement_interpretation_accuracy": _share(
            sum(wishes), len(wishes), "wishes in the requests that the written requirements contain"
        ),
        "task_routing_accuracy": _share(
            len(expected & assigned), len(expected | assigned),
            "expected specialists that got the building work, with unexpected ones counted as mistakes",
        ),
        "code_review_defect_detection": _share(
            review["found"], review["planted"],
            f"planted defects that the reviewer found, with {review['false_alarms']} false alarms on correct code",
        ),
        "test_generation_quality": _share(
            sum(r.mutations.get("caught", 0) for r in results), sum(r.mutations.get("total", 0) for r in results),
            "deliberate mistakes in the finished code that the agents' own tests noticed",
        ),
        "test_pass_rate": _share(
            hidden_passed, hidden_total,
            "hidden acceptance tests passed" + (f", which could not run for {', '.join(nothing)}" if nothing else ""),
        ),
        "debugging_success_rate": _share(
            sum(r.tasks_debugged_successfully for r in results), sum(r.tasks_debugged for r in results),
            "tasks that needed the Debugging Engineer and then succeeded",
        ),
        "time_to_completion": {
            "value": round(mean(r.seconds for r in finished), 1) if finished else None, "unit": "seconds",
            "count": f"{len(finished)} of {len(results)} projects completed",
            "note": "average over completed projects" if finished else "Not measured: no project was completed",
        },
        "cost_per_task": {
            "value": round(cost / succeeded, 4) if succeeded else None, "unit": "USD",
            "count": f"${cost:.2f} for {succeeded} tasks",
            "note": "all model spending, divided by succeeded tasks" if succeeded else "Not measured: no task succeeded",
        },
        "human_interventions": {
            "value": sum(len(r.interventions) for r in results), "unit": "decisions", "count": f"{len(results)} projects",
            "note": "decisions beyond approving the plan and accepting the result",
        },
        "failure_recovery_rate": _share(
            sum(r.tasks_recovered for r in results), sum(r.tasks_with_setback for r in results),
            "tasks with a failed or rejected attempt that succeeded in the end",
        ),
        "security_findings": {
            "value": sum(findings.values()), "unit": "findings",
            "count": ", ".join(f"{n} {level}" for level, n in findings.items()),
            "note": "reported by the Security Engineer, including those that were then fixed",
        },
    }  # fmt: skip
