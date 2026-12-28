"""Checks a generated Dockerfile before it is built."""

from __future__ import annotations

import re

ALLOWED_BASES = {"python", "node", "nginx", "postgres", "redis", "alpine", "debian", "ubuntu", "scratch"}


def check_dockerfile(source: str) -> None:
    """Raises ValueError with the reason when the Dockerfile asks for something it may not have."""
    joined = re.sub(r"\\\s*\n", " ", source)
    stages: set[str] = set()
    froms = 0
    for raw in joined.splitlines():
        line = raw.strip()
        if re.match(r"#\s*syntax\s*=", line, re.I):
            raise ValueError("custom Dockerfile syntax images are not allowed")
        if not line or line.startswith("#"):
            continue
        instruction, _, rest = line.partition(" ")
        instruction = instruction.upper()
        if instruction == "FROM":
            froms += 1
            parts = [p for p in rest.split() if not p.startswith("--")]
            image = parts[0]
            name = image.split("@")[0].split(":")[0].removeprefix("docker.io/").removeprefix("library/")
            if image not in stages and name not in ALLOWED_BASES:
                raise ValueError(
                    f"base image '{image}' is not allowed. Use one of: {', '.join(sorted(ALLOWED_BASES))}"
                )
            if len(parts) >= 3 and parts[1].lower() == "as":
                stages.add(parts[2])
        elif instruction == "ADD" and re.search(r"(https?|git)://|git@", rest):
            raise ValueError("ADD may not download from the internet")
        elif instruction == "RUN" and re.search(
            r"--(security|network)\s*=|--mount=\S*type=(ssh|secret)", rest
        ):
            raise ValueError("RUN may not change security, network, or use host secrets")
        elif instruction == "COPY" and (match := re.search(r"--from=(\S+)", rest)):
            source_stage = match.group(1)
            base = source_stage.split(":")[0]
            if source_stage not in stages and not source_stage.isdigit() and base not in ALLOWED_BASES:
                raise ValueError(f"COPY --from={source_stage} is not allowed")
    if not froms:
        raise ValueError("the Dockerfile has no FROM line")
