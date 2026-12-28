"""The command allowlist. Checked by the tool gateway and again by the sandbox runner.

Commands are always a program plus arguments. There is no shell, so pipes,
redirects and `&&` have no meaning here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath


class CommandRejected(ValueError):
    pass


_NPM_SCRIPTS = {"build", "lint", "test", "typecheck", "type-check", "format:check"}
_NPX_TOOLS = {"tsc", "next", "eslint", "vitest", "jest", "playwright", "prettier"}
_PROGRAMS = {
    "python", "pytest", "ruff", "mypy", "coverage", "alembic", "bandit", "semgrep", "pip-audit",
    "node", "npm", "npx",
}  # fmt: skip
_PYTHON_MODULES = {
    "pytest", "ruff", "mypy", "coverage", "alembic", "bandit", "compileall", "unittest", "json.tool",
}  # fmt: skip
MAX_ARGS = 60
MAX_ARG_LENGTH = 4000


@dataclass(frozen=True)
class Command:
    argv: tuple[str, ...]
    with_postgres: bool = False


def check_relative_path(value: str) -> None:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts:
        raise CommandRejected(f"'{value}' is outside the working copy")


def check_command(argv: list[str]) -> Command:
    """Validate a command. Raises CommandRejected with a reason the agent can act on."""
    if not argv or not all(isinstance(a, str) and a for a in argv):
        raise CommandRejected("a command needs a program and non-empty string arguments")
    if len(argv) > MAX_ARGS or any(len(a) > MAX_ARG_LENGTH or "\0" in a for a in argv):
        raise CommandRejected("the command is too long")

    with_postgres = argv[0] == "with-postgres"
    if with_postgres:
        argv = argv[1:]
        if not argv:
            raise CommandRejected("with-postgres needs a command to run")

    program, args = argv[0], argv[1:]
    if program not in _PROGRAMS:
        raise CommandRejected(
            f"'{program}' is not on the allowlist. Allowed programs: {', '.join(sorted(_PROGRAMS))}, "
            "optionally prefixed with with-postgres. There is no shell."
        )
    if program == "python":
        _check_python(args)
    elif program == "node":
        if args[:1] != ["--test"]:
            if not args or args[0].startswith("-"):
                raise CommandRejected("node may run --test or a script file from the working copy")
            check_relative_path(args[0])
    elif program == "npm":
        if args[:1] == ["test"]:
            pass
        elif len(args) < 2 or args[0] != "run" or args[1] not in _NPM_SCRIPTS:
            raise CommandRejected(
                f"npm may only run: {', '.join(sorted(_NPM_SCRIPTS))}. Use install_dependencies to install."
            )
    elif program == "npx":
        if args[:1] == ["--no-install"]:
            args = args[1:]
        if not args or args[0] not in _NPX_TOOLS:
            raise CommandRejected(f"npx may only run: {', '.join(sorted(_NPX_TOOLS))}")
    return Command(tuple(argv), with_postgres)


def _check_python(args: list[str]) -> None:
    if not args:
        raise CommandRejected("interactive Python is not available")
    if args[0] == "-c":
        return
    if args[0] == "-m":
        if len(args) < 2 or args[1] not in _PYTHON_MODULES:
            raise CommandRejected(f"python -m may only run: {', '.join(sorted(_PYTHON_MODULES))}")
        return
    if args[0].startswith("-") or not re.search(r"\.py$", args[0]):
        raise CommandRejected("python may run -c, -m <module>, or a .py file from the working copy")
    check_relative_path(args[0])
