"""The benchmarks themselves: a correct solution passes the hidden tests, and an unfinished one does not."""

import shutil

import pytest

from database.models.enums import TestState
from evaluation.grading import load_benchmarks, load_review_cases, mutation_check, mutations, run_hidden_tests
from sandbox.execution.client import SandboxClient

pytestmark = pytest.mark.docker
BENCHMARKS = {b.key: b for b in load_benchmarks()}


@pytest.mark.parametrize("key", BENCHMARKS)
def test_a_correct_solution_passes(key):
    benchmark = BENCHMARKS[key]
    result = run_hidden_tests(SandboxClient(), benchmark.folder / "reference", benchmark)
    assert result.state == TestState.PASSED, result.describe()
    assert result.total >= 3


@pytest.mark.parametrize("key", [k for k, b in BENCHMARKS.items() if b.repo])
def test_the_untouched_repository_fails(key):
    benchmark = BENCHMARKS[key]
    assert benchmark.repo
    assert run_hidden_tests(SandboxClient(), benchmark.repo, benchmark).state == TestState.FAILED


def test_an_empty_project_scores_nothing(tmp_path):
    result = run_hidden_tests(SandboxClient(), tmp_path, BENCHMARKS["crud"])
    assert result.state == TestState.NOT_EXECUTED


def test_planted_mistakes_show_whether_tests_are_any_good(tmp_path):
    code = tmp_path / "code"
    code.mkdir()
    (code / "requirements.txt").write_text("pytest\npytest-cov\n")
    (code / "age.py").write_text("def adult(age):\n    return age >= 18\n")
    test = code / "test_age.py"
    test.write_text("from age import adult\n\ndef test_adult():\n    assert adult(18) and not adult(17)\n")
    assert mutation_check(SandboxClient(), code).caught == 1
    test.write_text("from age import adult\n\ndef test_adult():\n    adult(18)\n")
    assert mutation_check(SandboxClient(), code).missed == ["age.py:2"]
    shutil.rmtree(code)


def test_mutations_change_one_thing_each():
    source = "def f(a, b):\n    if a and b > 2:\n        return a in b\n    if a:\n        return 1\n"
    changed = [text for _, text in mutations(source)]
    assert len(changed) == 4 and len(set(changed)) == 4


def test_planted_review_defects_point_at_real_lines():
    for case in load_review_cases():
        for defect in case.defects:
            assert (case.folder / "after" / defect.file).read_text().splitlines()[defect.line - 1].strip()
