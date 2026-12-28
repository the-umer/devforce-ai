"""Git operations on project repositories.

Layout per project, under WORKSPACE_ROOT/<project id>/:
    repo.git/      the repository
    integration/   working copy of the integration branch
    tasks/T-001/   one working copy per running task
"""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

from backend.config import get_settings

MAIN = "main"
INTEGRATION = "devforce/integration"
_SAFE_CONFIG = [
    "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "protocol.ext.allow=never",
    "-c", "commit.gpgsign=false", "-c", "gc.auto=0", "-c", "core.symlinks=false", "-c", "submodule.recurse=false",
]  # fmt: skip


class GitError(RuntimeError):
    pass


class MergeConflict(GitError):
    def __init__(self, files: list[str]) -> None:
        super().__init__(f"merge conflict in {', '.join(files)}")
        self.files = files


def git(
    args: list[str], cwd: Path | None = None, extra_env: dict[str, str] | None = None, timeout: int = 120
) -> str:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": "/nonexistent",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C.UTF-8",
        **{
            k: v
            for k, v in os.environ.items()
            if k in ("HTTPS_PROXY", "https_proxy", "NO_PROXY", "GIT_SSL_CAINFO")
        },
        **(extra_env or {}),
    }
    result = subprocess.run(
        ["git", *_SAFE_CONFIG, *args], cwd=cwd, env=env, capture_output=True, text=True, errors="replace",
        timeout=timeout, check=False,
    )  # fmt: skip
    if result.returncode != 0:
        raise GitError(f"git {args[0]} failed: {(result.stderr or result.stdout).strip()[-800:]}")
    return result.stdout


def _identity(name: str) -> dict[str, str]:
    email = f"{name}@devforce.local"
    return {
        "GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email,
    }  # fmt: skip


@dataclass(frozen=True)
class ProjectRepo:
    root: Path

    @classmethod
    def for_project(cls, project_id: uuid.UUID) -> ProjectRepo:
        return cls(get_settings().workspace_root.resolve() / str(project_id))

    @property
    def bare(self) -> Path:
        return self.root / "repo.git"

    @property
    def integration(self) -> Path:
        return self.root / "integration"

    def task_dir(self, key: str) -> Path:
        return self.root / "tasks" / key

    # --- Creating ------------------------------------------------------------

    def create_empty(self, title: str) -> None:
        if self.integration.exists():
            return
        self._reset()
        git(["init", "--bare", f"--initial-branch={MAIN}", str(self.bare)])
        seed = self.root / "seed"
        git(["clone", "--quiet", str(self.bare), str(seed)])
        (seed / ".gitignore").write_text(
            ".env\n.venv/\n__pycache__/\n*.pyc\nnode_modules/\n.next/\n.devforce/\n.coverage\n*.tsbuildinfo\nnext-env.d.ts\n"
        )
        git(["checkout", "-B", MAIN], seed)
        git(["add", "-A"], seed)
        git(["commit", "--quiet", "-m", f"Start {title}"], seed, _identity("manager"))
        git(["push", "--quiet", "origin", MAIN], seed)
        shutil.rmtree(seed)
        self._open_integration()

    def create_from_clone(self, url: str, branch: str = "", extra_env: dict[str, str] | None = None) -> None:
        if self.integration.exists():
            return
        self._reset()
        args = ["clone", "--bare", "--quiet", "--no-hardlinks"]
        git(
            [*args, *(["--branch", branch] if branch else []), "--", url, str(self.bare)],
            None,
            extra_env,
            600,
        )
        head = branch or git(["symbolic-ref", "--short", "HEAD"], self.bare).strip()
        if head != MAIN:
            git(["branch", "--force", MAIN, head], self.bare)
            git(["symbolic-ref", "HEAD", f"refs/heads/{MAIN}"], self.bare)
        self._open_integration()

    def create_from_folder(self, folder: Path) -> None:
        """Import a directory. Links are skipped, so nothing outside it is copied."""
        if self.integration.exists():
            return
        if (folder / ".git").is_dir():
            return self.create_from_clone(str(folder))
        self._reset()
        git(["init", "--bare", f"--initial-branch={MAIN}", str(self.bare)])
        seed = self.root / "seed"
        git(["clone", "--quiet", str(self.bare), str(seed)])

        def skip(directory: str, names: list[str]) -> set[str]:
            unwanted = {"node_modules", ".venv", "venv", "__pycache__", ".git", ".next", ".env"}
            return {n for n in names if n in unwanted or Path(directory, n).is_symlink()}

        shutil.copytree(folder, seed, dirs_exist_ok=True, ignore=skip)
        git(["checkout", "-B", MAIN], seed)
        git(["add", "-A"], seed)
        git(
            ["commit", "--quiet", "--allow-empty", "-m", "Import existing project"],
            seed,
            _identity("manager"),
        )
        git(["push", "--quiet", "origin", MAIN], seed)
        shutil.rmtree(seed)
        self._open_integration()

    def _reset(self) -> None:
        # Only reached when no integration copy exists, that is, after an interrupted start.
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True)

    def _open_integration(self) -> None:
        git(["worktree", "add", "--quiet", "-B", INTEGRATION, str(self.integration), MAIN], self.bare)

    # --- Tasks ---------------------------------------------------------------

    def open_task(self, key: str) -> tuple[Path, str]:
        """The task's own working copy, created from the current integration state."""
        path = self.task_dir(key)
        branch = f"devforce/{key}"
        if not path.exists():
            git(["worktree", "prune"], self.bare)
            exists = git(["branch", "--list", branch], self.bare).strip()
            if exists:
                git(["worktree", "add", "--quiet", str(path), branch], self.bare)
            else:
                git(["worktree", "add", "--quiet", "-b", branch, str(path), INTEGRATION], self.bare)
        base = git(["merge-base", branch, INTEGRATION], self.bare).strip()
        return path, base

    def commit(self, path: Path, author: str, message: str) -> str | None:
        """Record everything in the working copy. Returns None if nothing changed."""
        git(["add", "-A"], path)
        if not git(["status", "--porcelain"], path).strip():
            return None
        git(["commit", "--quiet", "-m", message], path, _identity(author))
        return self.head(path)

    def update_from_integration(self, key: str) -> None:
        """Bring other tasks' merged work into this task. Raises MergeConflict and leaves the copy unchanged."""
        self._merge(self.task_dir(key), INTEGRATION, f"Bring {key} up to date", "manager")

    def merge_task(self, key: str, title: str) -> str:
        # Test runs leave files here, such as a generated package-lock.json. They would block the merge.
        git(["reset", "--quiet", "--hard"], self.integration)
        git(["clean", "--quiet", "-fd"], self.integration)
        self._merge(self.integration, f"devforce/{key}", f"Merge {key}: {title}", "manager")
        return self.head(self.integration)

    def _merge(self, path: Path, branch: str, message: str, author: str) -> None:
        try:
            git(["merge", "--no-ff", "--no-edit", "-m", message, branch], path, _identity(author))
        except GitError:
            files = git(["diff", "--name-only", "--diff-filter=U"], path).split()
            if not files:  # it failed for another reason, which must not look like a conflict
                raise
            git(["merge", "--abort"], path)
            raise MergeConflict(files) from None

    def close_task(self, key: str) -> None:
        if self.task_dir(key).exists():
            git(["worktree", "remove", "--force", str(self.task_dir(key))], self.bare)

    def merge_to_main(self, message: str) -> str:
        """Only called after the owner approved it."""
        target = self.root / "main"
        if not target.exists():
            git(["worktree", "add", "--quiet", str(target), MAIN], self.bare)
        self._merge(target, INTEGRATION, message, "owner-approved")
        return self.head(target)

    # --- Reading -------------------------------------------------------------

    @staticmethod
    def head(path: Path) -> str:
        return git(["rev-parse", "HEAD"], path).strip()

    @staticmethod
    def changed_files(path: Path, base: str) -> list[str]:
        """Committed and uncommitted changes since `base`, new files included."""
        tracked = git(["diff", "--name-only", "-z", base], path).split("\0")
        new = git(["ls-files", "--others", "--exclude-standard", "-z"], path).split("\0")
        return sorted({f for f in [*tracked, *new] if f})

    @staticmethod
    def diff(path: Path, base: str, files: list[str] | None = None) -> str:
        git(["add", "--intent-to-add", "-A"], path)
        return git(["diff", "--no-ext-diff", "--no-textconv", base, "--", *(files or [])], path)

    @staticmethod
    def existed_at(path: Path, commit: str, file: str) -> bool:
        try:
            git(["cat-file", "-e", f"{commit}:{file}"], path)
            return True
        except GitError:
            return False

    @staticmethod
    def log(path: Path, limit: int = 20) -> str:
        return git(["log", f"-{limit}", "--format=%h %an: %s"], path)

    def files(self, branch: str) -> list[str]:
        return [f for f in git(["ls-tree", "-r", "--name-only", "-z", branch], self.bare).split("\0") if f]

    def read(self, branch: str, file: str) -> str | None:
        """A file's content, or None. `file` is looked up in the listing, so it can only name a tracked file."""
        return (
            git(["cat-file", "blob", f"{branch}:{file}"], self.bare) if file in self.files(branch) else None
        )

    def branch_diff(self) -> str:
        return git(["diff", "--no-ext-diff", "--no-textconv", f"{MAIN}...{INTEGRATION}"], self.bare)

    def archive(self, target: Path, branch: str = INTEGRATION) -> Path:
        git(["archive", "--format=zip", f"--output={target}", branch], self.bare)
        return target
