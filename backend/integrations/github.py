"""GitHub access. Reading a repository, and publishing a branch with a pull request after the owner asked for it."""

from __future__ import annotations

import base64
import re

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import get_settings
from database.models import GithubRepository, Project
from database.models.enums import ProjectStatus
from database.session import session_scope
from monitoring.events import emit
from tools.git.repository import INTEGRATION, ProjectRepo, git

_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}$")


class GithubError(ValueError):
    pass


def _token() -> str:
    token = get_settings().github_token
    return token.get_secret_value() if token else ""


def _api(method: str, path: str, **options) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "devforce-ai",
    }
    if _token():
        headers["Authorization"] = f"Bearer {_token()}"
    try:
        reply = httpx.request(
            method, get_settings().github_api_url + path, headers=headers, timeout=30, **options
        )
    except httpx.HTTPError as error:
        raise GithubError(f"GitHub could not be reached: {type(error).__name__}") from error
    if reply.status_code >= 400:
        try:
            detail = reply.json().get("message", "")
        except ValueError:
            detail = ""
        raise GithubError(f"GitHub answered {reply.status_code}: {detail}"[:300])
    return reply.json()


def repository_info(full_name: str) -> dict:
    if not _NAME.match(full_name):
        raise GithubError("Give the repository as owner/name.")
    data = _api("GET", f"/repos/{full_name}")
    return {
        "full_name": data["full_name"],
        "default_branch": data["default_branch"],
        "clone_url": data["clone_url"],
        "private": data["private"],
    }


def _git_credentials() -> dict[str, str]:
    """Handed to git through its environment, so the token never appears in a command line, URL or file."""
    if not _token():
        return {}
    basic = base64.b64encode(f"x-access-token:{_token()}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
    }  # fmt: skip


def clone_source(project: Project, repo: ProjectRepo) -> None:
    info = repository_info(project.source["full_name"])
    branch = project.source.get("branch") or info["default_branch"]
    repo.create_from_clone(info["clone_url"], branch, _git_credentials())
    with session_scope() as session:
        if not session.scalar(select(GithubRepository).where(GithubRepository.project_id == project.id)):
            session.add(
                GithubRepository(project_id=project.id, full_name=info["full_name"], default_branch=branch)
            )


def pull_request_text(project: Project) -> tuple[str, str]:
    report = project.final_report
    validation = report.get("validation", {})
    suites = "\n".join(
        f"- {s['suite']}: {s['state']} ({s['passed']} passed, {s['failed']} failed)"
        for s in report.get("suites", [])
    )
    tasks = "\n".join(
        f"- {t['key']} {t['title']}" for t in report.get("tasks", []) if t["status"] == "completed"
    )
    limits = "\n".join(f"- {x}" for x in validation.get("known_limitations", []))
    body = (
        f"{validation.get('summary', '')}\n\n## Work done\n\n{tasks or '- None'}\n\n## Test results\n\n{suites or '- No tests were executed'}"
        f"\n\n## Known limitations\n\n{limits or '- None known'}\n\nPrepared by DevForce AI."
    )
    return project.name, body


def publish_pull_request(session: Session, project: Project) -> GithubRepository:
    """Push to a branch of its own and open a pull request. Never pushes to the default branch."""
    row = session.scalar(
        select(GithubRepository).where(GithubRepository.project_id == project.id).with_for_update()
    )
    if not row:
        raise GithubError("This project does not come from GitHub.")
    if project.status != ProjectStatus.COMPLETED:
        raise GithubError("Accept the result first. Only accepted work can be published.")
    if row.pull_request_url:
        return row
    if not _token():
        raise GithubError("GITHUB_TOKEN is not set, so nothing can be published.")
    branch = (
        f"devforce/{re.sub(r'[^a-z0-9]+', '-', project.name.lower()).strip('-')[:40]}-{str(project.id)[:8]}"
    )
    if branch == row.default_branch:
        raise GithubError("Refusing to push to the default branch.")
    repo = ProjectRepo.for_project(project.id)
    url = f"https://github.com/{row.full_name}.git"
    git(["push", url, f"refs/heads/{INTEGRATION}:refs/heads/{branch}"], repo.bare, _git_credentials(), 300)
    title, body = pull_request_text(project)
    data = _api(
        "POST",
        f"/repos/{row.full_name}/pulls",
        json={"title": title, "body": body, "head": branch, "base": row.default_branch},
    )
    row.pull_request_number, row.pull_request_url = data["number"], data["html_url"]
    emit(
        session,
        "github.pull_request",
        actor="owner",
        project=project,
        summary=f"Opened pull request {data['number']}",
        data={"url": data["html_url"]},
    )
    return row
