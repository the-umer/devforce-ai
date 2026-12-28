"""Keeps file access inside one working copy."""

from __future__ import annotations

from pathlib import Path, PurePosixPath


class PathRefused(ValueError):
    pass


def resolve_inside(root: Path, relative: str) -> Path:
    """The real path for `relative`. Refuses absolute paths, `..`, Git internals and every symbolic link."""
    pure = PurePosixPath(relative.replace("\\", "/"))
    if pure.is_absolute() or ".." in pure.parts or "\0" in relative:
        raise PathRefused(f"'{relative}' is outside the project")
    if ".git" in pure.parts:
        raise PathRefused("Git's own files cannot be accessed")
    path = root
    for part in pure.parts:
        path = path / part
        if path.is_symlink():
            raise PathRefused(f"'{relative}' passes through a symbolic link")
    if not path.resolve().is_relative_to(root.resolve()):
        raise PathRefused(f"'{relative}' is outside the project")
    return path
