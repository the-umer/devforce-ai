"""Optional files in Dockerfiles must never be the only thing a COPY asks for."""

from pathlib import Path

ROOT = Path(__file__).parents[2]
DOCKERFILES = [
    ROOT / "docker/Dockerfile",
    ROOT / "docker/Dockerfile.dashboard",
    ROOT / "sandbox/docker/Dockerfile.sandbox",
]


def test_optional_files_are_copied_together_with_a_file_that_always_exists() -> None:
    # BuildKit fails with "lstat ...: no such file or directory" when every source is a pattern without a match.
    optional = 0
    for dockerfile in DOCKERFILES:
        for line in dockerfile.read_text().splitlines():
            if line.startswith("COPY ") and "[" in line:
                optional += 1
                sources = [word for word in line.split()[1:-1] if not word.startswith("--")]
                assert any("[" not in source for source in sources), f"{dockerfile.name}: {line}"
    assert optional == len(DOCKERFILES)
