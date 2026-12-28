"""Builds a knowledge base from a repository without using a model."""

from __future__ import annotations

import ast
import json
import re
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from memory.retrieval.store import remember

_SKIP = {".git", "node_modules", ".next", ".venv", "venv", "__pycache__", "dist", "build", "vendor", "target"}
_LANGUAGES = {
    ".py": "Python", ".ts": "TypeScript", ".tsx": "TypeScript", ".js": "JavaScript", ".jsx": "JavaScript", ".go": "Go",
    ".rs": "Rust", ".java": "Java", ".rb": "Ruby", ".php": "PHP", ".cs": "C#", ".sql": "SQL", ".html": "HTML", ".css": "CSS",
}  # fmt: skip
_MANIFESTS = {
    "requirements.txt", "pyproject.toml", "package.json", "go.mod", "Cargo.toml", "pom.xml", "Gemfile", "composer.json",
    "Dockerfile", "docker-compose.yml", "alembic.ini",
}  # fmt: skip


def inspect_repository(root: Path, max_files: int = 3000) -> dict[str, Any]:
    languages: Counter[str] = Counter()
    manifests: list[str] = []
    files: dict[str, str] = {}
    total = 0
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if _SKIP & set(relative.parts) or path.is_symlink() or not path.is_file():
            continue
        total += 1
        if path.name in _MANIFESTS:
            manifests.append(relative.as_posix())
        language = _LANGUAGES.get(path.suffix)
        if language and path.stat().st_size < 400_000:
            languages[language] += 1
            if len(files) < max_files:
                files[relative.as_posix()] = _outline(path)
    top = sorted({p.split("/")[0] for p in files if "/" in p})
    return {
        "total_files": total,
        "languages": dict(languages.most_common()),
        "manifests": manifests,
        "top_folders": top,
        "frameworks": _frameworks(root, manifests),
        "files": files,
    }


def _outline(path: Path) -> str:
    text = path.read_bytes().decode(errors="replace")
    if path.suffix == ".py":
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            return "Python file that does not parse"
        names = []
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                methods = [n.name for n in node.body if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]
                names.append(f"class {node.name}({', '.join(methods[:15])})")
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                names.append(f"def {node.name}")
        doc = (ast.get_docstring(tree) or "").split("\n")[0]
        return "; ".join(filter(None, [doc, *names[:60]])) or "module without definitions"
    found = re.findall(
        r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:function|class|const|interface|type|func)\s+(\w+)",
        text,
        re.M,
    )
    return ", ".join(dict.fromkeys(found[:60])) or f"{text.count(chr(10)) + 1} lines"


def _frameworks(root: Path, manifests: list[str]) -> list[str]:
    known = [
        "fastapi",
        "django",
        "flask",
        "sqlalchemy",
        "alembic",
        "pytest",
        "next",
        "react",
        "vue",
        "express",
        "tailwindcss",
        "vitest",
        "jest",
    ]
    found: set[str] = set()
    for manifest in manifests:
        text = (root / manifest).read_bytes().decode(errors="replace").lower()
        if manifest.endswith("package.json"):
            try:
                data = json.loads(text)
                names = set(data.get("dependencies", {})) | set(data.get("devdependencies", {}))
            except (ValueError, TypeError, AttributeError):
                names = set()
            found |= {k for k in known if k in names}
        elif manifest.endswith((".txt", ".toml")):
            found |= {k for k in known if re.search(rf"\b{k}\b", text)}
    return sorted(found)


def build_knowledge_base(
    session: Session, owner_id: uuid.UUID, project_id: uuid.UUID, root: Path
) -> dict[str, Any]:
    facts = inspect_repository(root)
    files = facts.pop("files")
    remember(
        session,
        owner_id,
        project_id,
        "repository",
        "overview",
        json.dumps(facts, indent=1),
        "repository scan",
    )
    by_folder: dict[str, list[str]] = {}
    for path, outline in files.items():
        by_folder.setdefault(str(Path(path).parent), []).append(f"{path}: {outline}")
    for folder, lines in by_folder.items():
        remember(session, owner_id, project_id, "code", folder, "\n".join(lines), "repository scan")
    return facts
