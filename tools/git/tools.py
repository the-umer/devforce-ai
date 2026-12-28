from __future__ import annotations

from pydantic import Field

from sandbox.policies.commands import CommandRejected, check_relative_path
from tools.base import Denied, Tool, ToolContext, ToolInput, ToolResult, clip, untrusted
from tools.git.repository import ProjectRepo


class GitDiff(ToolInput):
    paths: list[str] = Field(
        default=[], max_length=30, description="Limit the diff to these files or folders."
    )


def check_diff(context: ToolContext, args: GitDiff) -> None:
    try:
        for path in args.paths:
            check_relative_path(path)
    except CommandRejected as error:
        raise Denied(str(error)) from None


def git_diff(context: ToolContext, args: GitDiff) -> ToolResult:
    text = ProjectRepo.diff(context.root, context.base_commit, args.paths)
    if not text:
        return ToolResult("This task has not changed anything yet.")
    files = ProjectRepo.changed_files(context.root, context.base_commit)
    return ToolResult(
        f"{len(files)} changed files: {', '.join(files[:80])}\n{untrusted('diff', clip(text, 80_000))}"
    )


class GitLog(ToolInput):
    limit: int = Field(default=20, ge=1, le=100)


def git_log(context: ToolContext, args: GitLog) -> ToolResult:
    return ToolResult(untrusted("commit history", ProjectRepo.log(context.root, args.limit)))


TOOLS = [
    Tool(
        "git_diff",
        "Show what this task has changed compared with where it started.",
        GitDiff,
        git_diff,
        check_diff,
    ),
    Tool("git_log", "Show recent commits.", GitLog, git_log),
]
