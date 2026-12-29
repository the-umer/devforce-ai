"""The evaluation, rehearsed with scripted replies: does it count what really happened?"""

import json
import sys

import pytest
from helpers import SCENARIOS, use_scenario

from agents.llm.registry import get_provider
from backend.config import get_settings
from evaluation import run
from evaluation.grading import load_benchmarks, load_review_cases
from evaluation.harness import evaluation_owner, run_review_cases

pytestmark = [pytest.mark.docker, pytest.mark.postgres]


@pytest.fixture(autouse=True)
def _keep_logging(monkeypatch):
    # The command line would tie the log to this test's output, which is closed when the next test runs.
    monkeypatch.setattr(run, "configure_logging", lambda: None)


def test_a_benchmark_from_request_to_report(clean_database, monkeypatch, tmp_path):
    use_scenario(monkeypatch, tmp_path, "booking/debug.yaml")
    target = run.evaluate(
        load_benchmarks(["bug_fix"]), review_cases=False, budget_usd=1, minutes=5, parallel=1, folder=tmp_path
    )
    report = json.loads(target.read_text())
    assert report["kind"] == "rehearsal" and report["models_used"] == ["scripted:scripted"]
    assert not report["could_not_be_run"]
    [project] = report["projects"]
    assert project["status"] == "completed" and not project["interventions"]
    assert project["hidden_tests"]["state"] == "passed", project["hidden_tests"]
    assert project["assigned_agents"] == ["debugger"]
    measures = report["measures"]
    assert len(measures) == 12
    assert measures["task_routing_accuracy"]["value"] == 100
    assert measures["debugging_success_rate"]["value"] == 100
    assert 0 < measures["test_generation_quality"]["value"] <= 100
    # Without data there is no number.
    for name in (
        "requirement_interpretation_accuracy",
        "code_review_defect_detection",
        "failure_recovery_rate",
    ):
        assert measures[name]["value"] is None and measures[name]["note"].startswith("Not measured")
    assert "says nothing about" in target.with_suffix(".md").read_text()


def test_a_project_that_goes_wrong_scores_zero_and_is_still_reported(clean_database, monkeypatch, tmp_path):
    use_scenario(monkeypatch, tmp_path, "booking/reviews.yaml")  # has no replies for the first step
    target = run.evaluate(
        load_benchmarks(["bug_fix"]), review_cases=False, budget_usd=1, minutes=5, parallel=1, folder=tmp_path
    )
    [project] = json.loads(target.read_text())["projects"]
    assert project["status"] == "paused" and "no entry" in project["error"]
    assert project["hidden_tests"]["failed"] and project["tasks_succeeded"] == 0


def test_reviewer_cases(clean_database, monkeypatch, tmp_path):
    use_scenario(monkeypatch, tmp_path, "booking/reviews.yaml")
    result = run_review_cases(evaluation_owner(), load_review_cases(), budget_usd=1)
    assert (result["found"], result["planted"], result["false_alarms"], result["without_result"]) == (
        1,
        4,
        1,
        0,
    )


def test_scripted_replies_are_not_a_benchmark(monkeypatch, capsys):
    monkeypatch.setattr(get_settings(), "scripted_scenario", SCENARIOS / "booking/debug.yaml")
    get_provider.cache_clear()
    monkeypatch.setattr(sys, "argv", ["run", "--yes"])
    assert run.main() == 2
    assert "no model would be measured" in capsys.readouterr().err
