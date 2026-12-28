import pytest

from sandbox.execution.egress import is_allowed
from sandbox.policies.commands import CommandRejected, check_command
from sandbox.policies.dockerfile import check_dockerfile


@pytest.mark.parametrize(
    "argv",
    [
        ["pytest", "-q"], ["python", "-m", "pytest"], ["python", "scripts/x.py", "--a"], ["ruff", "check", "."],
        ["with-postgres", "alembic", "upgrade", "head"], ["npm", "run", "build"], ["npx", "--no-install", "tsc"],
    ],
)  # fmt: skip
def test_allowed(argv):
    assert check_command(argv).argv


@pytest.mark.parametrize(
    "argv",
    [
        [], [""], ["sh", "-c", "ls"], ["bash"], ["curl", "http://x"], ["git", "push"], ["docker", "run"], ["rm", "-rf", "."],
        ["python"], ["python", "-m", "pip", "install", "x"], ["python", "/etc/x.py"], ["python", "../x.py"],
        ["npm", "publish"], ["npm", "run", "deploy"], ["npx", "cowsay"], ["node", "-e", "1"], ["with-postgres", "sh"],
        ["with-postgres"], ["/bin/sh"], ["pytest"] + ["x"] * 100,
    ],
)  # fmt: skip
def test_refused(argv):
    with pytest.raises(CommandRejected):
        check_command(argv)


def test_dockerfile_policy():
    check_dockerfile(
        "FROM python:3.12-slim AS build\nRUN pip install x\nFROM python:3.12-slim\nCOPY --from=build /a /a\n"
    )
    for bad in (
        "RUN x",
        "FROM evil.test/x",
        "# syntax=evil/frontend\nFROM python:3",
        "FROM python:3\nADD https://x /y",
        "FROM python:3\nRUN --security=insecure x",
        "FROM python:3\nRUN --mount=type=secret,id=a cat x",
        "FROM python:3\nCOPY --from=evil.test/x /a /a",
    ):
        with pytest.raises(ValueError):
            check_dockerfile(bad)


def test_egress_allows_registries_only():
    assert is_allowed("pypi.org:443")
    for target in ("pypi.org:80", "evil.test:443", "pypi.org.evil.test:443", "10.0.0.1:443", "pypi.org"):
        assert not is_allowed(target)
