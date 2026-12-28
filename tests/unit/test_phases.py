"""Phase 1 must work without anything from the later phases."""

import ast
from pathlib import Path

ROOT = Path(__file__).parents[2]
CORE = [
    "agents",
    "backend",
    "database/models",
    "evaluation",
    "memory",
    "monitoring",
    "orchestration",
    "sandbox",
    "tools",
]


def test_the_core_does_not_import_integrations():
    for folder in CORE:
        for file in (ROOT / folder).rglob("*.py"):
            if {"hidden_tests", "reference", "repo", "review_cases"} & set(file.parts):
                continue
            for node in ast.walk(ast.parse(file.read_text())):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
                names += [node.module or ""] if isinstance(node, ast.ImportFrom) else []
                assert not any(n.split(".")[0] == "integrations" for n in names), file
