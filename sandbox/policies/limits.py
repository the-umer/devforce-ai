"""Resource profiles. The runner accepts a profile name, never raw Docker options."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Profile:
    memory_mb: int
    cpus: float
    pids: int
    work_mb: int
    tmp_mb: int
    max_seconds: int


PROFILES = {
    "python": Profile(memory_mb=1024, cpus=2, pids=256, work_mb=256, tmp_mb=512, max_seconds=300),
    "node": Profile(memory_mb=3072, cpus=2, pids=512, work_mb=1024, tmp_mb=512, max_seconds=600),
    "install": Profile(memory_mb=2048, cpus=2, pids=256, work_mb=64, tmp_mb=1024, max_seconds=600),
}

MAX_OUTPUT_CHARS = 60_000
MAX_UPLOAD_BYTES = 80 * 1024 * 1024
MAX_COLLECT_BYTES = 40 * 1024 * 1024
MAX_DEPENDENCY_MB = 1500
