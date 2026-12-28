from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from database.models import TestReport
from tools.testing.suites import SuiteResult


def save_report(
    session: Session, project_id: uuid.UUID, task_id: uuid.UUID | None, attempt: int, result: SuiteResult,
    trigger: str, commit: str | None,
) -> TestReport:  # fmt: skip
    report = TestReport(
        project_id=project_id, task_id=task_id, attempt=attempt, suite=result.suite[:40], trigger=trigger,
        state=result.state, total=result.total, passed=result.passed, failed=result.failed, skipped=result.skipped,
        coverage_percent=result.coverage_percent, cases=result.cases[:2000],
        output_tail=result.output[-8000:].replace("\0", ""), commit=commit, duration_ms=result.duration_ms,
    )  # fmt: skip
    session.add(report)
    session.flush()
    return report
