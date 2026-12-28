"""Starts, uses and removes sandbox containers with the Docker command line.

Every container is built from fixed options in this file. Nothing an agent sends
can add a mount, a capability, a network or a privilege.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import time
import uuid
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from sandbox.execution.protocol import (
    AuditSpec,
    ExecResult,
    ExecSpec,
    ImageResult,
    ImageSpec,
    InstallResult,
    InstallSpec,
)
from sandbox.policies.commands import check_command, check_relative_path
from sandbox.policies.dockerfile import check_dockerfile
from sandbox.policies.limits import MAX_COLLECT_BYTES, MAX_DEPENDENCY_MB, MAX_OUTPUT_CHARS, PROFILES, Profile

LABEL = "devforce.sandbox=1"
UID = "10001"
IMAGE = os.environ.get("SANDBOX_IMAGE", "devforce-sandbox:latest")
REGISTRY_NETWORK = os.environ.get("SANDBOX_REGISTRY_NETWORK", "devforce-registry")
EGRESS_PROXY = os.environ.get("SANDBOX_EGRESS_PROXY", "http://egress:3128")
BUILDER = os.environ.get("SANDBOX_BUILDER", "devforce-builder")
# Optional root certificate for networks whose proxy inspects TLS.
_CA_FILE = Path(__file__).parent.parent / "docker/extra-ca.crt"
EXTRA_CA = os.environ.get("SANDBOX_EXTRA_CA_FILE") or (str(_CA_FILE) if _CA_FILE.is_file() else "")
KEEP_DEPENDENCY_SETS = 40
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
# Settings that change how the interpreter or the container itself starts.
_ENV_RESERVED = {"PATH", "PYTHONHOME", "PYTHONPATH", "NODE_OPTIONS", "HOME"}
_install_locks: dict[str, threading.Lock] = {}
_install_guard = threading.Lock()


class SandboxError(RuntimeError):
    """The sandbox itself failed, as opposed to the command inside it."""


def docker(*args: str, stdin: bytes | None = None, timeout: float = 60) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["docker", *args], input=stdin, capture_output=True, timeout=timeout, check=False)


def _must(result: subprocess.CompletedProcess[bytes], what: str) -> subprocess.CompletedProcess[bytes]:
    if result.returncode != 0:
        raise SandboxError(f"{what}: {result.stderr.decode(errors='replace')[-800:]}")
    return result


def _tail(raw: bytes) -> str:
    text = raw.decode(errors="replace")
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    half = MAX_OUTPUT_CHARS // 2
    return f"{text[:half]}\n[... {len(text) - MAX_OUTPUT_CHARS} characters left out ...]\n{text[-half:]}"


def _hardening(profile: Profile, seconds: int) -> list[str]:
    return [
        "--rm", "--init", "--label", LABEL,
        "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--user", f"{UID}:{UID}",
        "--memory", f"{profile.memory_mb}m", "--memory-swap", f"{profile.memory_mb}m",
        "--cpus", str(profile.cpus), "--pids-limit", str(profile.pids),
        "--ulimit", "nofile=4096:4096", "--ulimit", "core=0:0",
        "--tmpfs", f"/work:size={profile.work_mb}m,uid={UID},gid={UID},mode=0755,exec",
        "--tmpfs", f"/tmp:size={profile.tmp_mb}m,mode=1777,exec",
        "--env", "HOME=/tmp", "--stop-timeout", "1",
        "--label", f"devforce.expires={int(time.time()) + seconds + 120}",
    ]  # fmt: skip


class Container:
    """A container that lives for one request and is always removed."""

    def __init__(self, options: list[str], seconds: int, image: str = IMAGE) -> None:
        self.name = f"devforce-sbx-{uuid.uuid4().hex[:16]}"
        # `sleep` bounds the lifetime even if the runner dies: --rm then removes it.
        self._create = ["run", "--detach", "--name", self.name, *options, image, "sleep", str(seconds + 60)]

    def __enter__(self) -> Container:
        _must(docker(*self._create), "could not start the sandbox")
        return self

    def __exit__(self, *_: object) -> None:
        with contextlib.suppress(subprocess.TimeoutExpired):
            docker("rm", "--force", "--volumes", self.name, timeout=30)

    def upload(self, tar: bytes, target: str = "/work") -> None:
        result = docker(
            "exec", "--interactive", self.name, "tar", "-x", "--no-same-owner", "-C", target, stdin=tar
        )
        if result.returncode != 0:
            raise SandboxError(f"could not copy files in: {result.stderr.decode(errors='replace')[-500:]}")

    def run(self, argv: list[str], cwd: str, env: dict[str, str], timeout: int) -> ExecResult:
        options = ["exec", "--workdir", str(PurePosixPath("/work") / cwd)]
        for key, value in env.items():
            options += ["--env", f"{key}={value}"]
        started = time.monotonic()
        try:
            result = docker(*options, self.name, *argv, timeout=timeout)
        except subprocess.TimeoutExpired as expired:
            return ExecResult(
                exit_code=None,
                stdout=_tail(expired.stdout or b""),
                stderr=_tail(expired.stderr or b""),
                timed_out=True,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
        return ExecResult(
            exit_code=result.returncode,
            stdout=_tail(result.stdout),
            stderr=_tail(result.stderr),
            out_of_memory=result.returncode == 137,
            duration_ms=int((time.monotonic() - started) * 1000),
        )

    def collect(self, paths: list[str]) -> str:
        found = [p for p in paths if docker("exec", self.name, "test", "-e", f"/work/{p}").returncode == 0]
        if not found:
            return ""
        result = docker("exec", self.name, "tar", "-c", "-C", "/work", "--", *found, timeout=60)
        if result.returncode != 0 or len(result.stdout) > MAX_COLLECT_BYTES:
            return ""
        return base64.b64encode(result.stdout).decode()


def _check_env(env: dict[str, str]) -> None:
    for key, value in env.items():
        if not _ENV_NAME.match(key) or key in _ENV_RESERVED or key.startswith("LD_") or "\0" in value:
            raise ValueError(f"environment variable '{key}' is not allowed")


def execute(spec: ExecSpec, tar: bytes) -> ExecResult:
    command = check_command(spec.argv)
    for path in [spec.cwd, spec.node_dir, *spec.collect]:
        check_relative_path(path)
    _check_env(spec.env)
    profile = PROFILES[spec.profile]
    timeout = min(spec.timeout_seconds, profile.max_seconds)
    options = [*_hardening(profile, timeout), "--network", "none"]
    env = dict(spec.env)
    if spec.python_deps:
        options += ["--mount", f"type=volume,src=devforce-deps-{spec.python_deps},dst=/deps/py,readonly"]
        env["PYTHONPATH"] = "/deps/py"
    if spec.node_deps:
        target = PurePosixPath("/work") / spec.node_dir / "node_modules"
        # Docker would create the folders above the mount as root, so give each its own tmpfs.
        for parent in reversed(target.parents[: len(PurePosixPath(spec.node_dir).parts)]):
            options += ["--tmpfs", f"{parent}:size={profile.work_mb}m,uid={UID},gid={UID},mode=0755,exec"]
        options += [
            "--mount",
            f"type=volume,src=devforce-deps-{spec.node_deps},dst={target},readonly,volume-subpath=node_modules",
        ]
    argv = [*(["with-postgres"] if command.with_postgres else []), *command.argv]
    with Container(options, timeout) as container:
        container.upload(tar)
        result = container.run(argv, spec.cwd, env, timeout)
        if not result.timed_out:
            result.collected_tar_b64 = container.collect(spec.collect)
        return result


def _tar_file(tar: bytes, name: str) -> bytes | None:
    with tarfile.open(fileobj=io.BytesIO(tar)) as archive:
        with contextlib.suppress(KeyError):
            member = archive.extractfile(name)
            return member.read() if member else None
    return None


def install(spec: InstallSpec, tar: bytes) -> InstallResult:
    """Download dependencies into a volume named after the manifest's hash.

    This is the only kind of container with a network, and that network reaches
    package registries only. Install scripts do not run, and no project code is present.
    """
    names = ["requirements.txt"] if spec.ecosystem == "python" else ["package.json", "package-lock.json"]
    files = {name: content for name in names if (content := _tar_file(tar, name)) is not None}
    if names[0] not in files:
        raise ValueError(f"{names[0]} is missing")
    if spec.ecosystem == "python" and re.search(
        rb"(?m)^\s*(-|git\+|https?:|file:|\.|/)|@\s*(git|https?|file)", files[names[0]]
    ):
        raise ValueError(
            "requirements may only name packages from the registry, without options, URLs or paths"
        )
    if spec.ecosystem == "python" and _already_installed(files["requirements.txt"]):
        return InstallResult(ok=True, cached=True, output="Everything needed is preinstalled in the sandbox.")
    digest = hashlib.sha256(
        b"\0".join([spec.ecosystem.encode(), *(k.encode() + b"\0" + v for k, v in sorted(files.items()))])
    )
    deps_id = digest.hexdigest()[:32]
    volume = f"devforce-deps-{deps_id}"
    with _install_guard:
        lock = _install_locks.setdefault(deps_id, threading.Lock())
    with lock:
        ready = docker("volume", "inspect", "--format", '{{index .Labels "devforce.kind"}}', volume)
        if ready.returncode == 0 and docker("volume", "inspect", f"{volume}-ready").returncode == 0:
            return InstallResult(ok=True, deps_id=deps_id, cached=True, lockfile=_read_lockfile(volume))
        docker("volume", "rm", "--force", volume)
        _must(docker("volume", "create", "--label", LABEL, "--label", "devforce.kind=deps", volume), "volume")
        result, lockfile = _run_install(spec, files, volume)
        output = _tail((result.stdout + "\n" + result.stderr).encode())
        if not result.ok:
            docker("volume", "rm", "--force", volume)
            return InstallResult(ok=False, output=output)
        docker("volume", "create", "--label", LABEL, f"{volume}-ready")
        _drop_old_dependencies()
        return InstallResult(ok=True, deps_id=deps_id, output=output, lockfile=lockfile)


def _drop_old_dependencies() -> None:
    """Keeps the newest sets. One that is in use cannot be removed, and a removed one is installed again."""
    names = docker("volume", "ls", "--quiet", "--filter", "name=devforce-deps-").stdout.decode().split()
    sets = [n for n in names if not n.endswith("-ready")]
    if len(sets) <= KEEP_DEPENDENCY_SETS:
        return
    dated = docker("volume", "inspect", "--format", "{{.CreatedAt}} {{.Name}}", *sets).stdout.decode()
    for line in sorted(dated.splitlines())[:-KEEP_DEPENDENCY_SETS]:
        name = line.rsplit(" ", 1)[1]
        # The marker goes first: a set without it counts as not installed.
        docker("volume", "rm", f"{name}-ready")
        docker("volume", "rm", name)


def _already_installed(requirements: bytes) -> bool:
    check = docker("run", "--rm", "--interactive", "--network", "none", "--cap-drop", "ALL", "--read-only",
                   "--label", LABEL, IMAGE, "python", "/opt/devforce/check_requirements.py", "/dev/stdin",
                   stdin=requirements)  # fmt: skip
    return check.returncode == 0


def _read_lockfile(volume: str) -> str | None:
    found = docker("run", "--rm", "--network", "none", "--cap-drop", "ALL", "--read-only", "--label", LABEL,
                   "--mount", f"type=volume,src={volume},dst=/deps,readonly", IMAGE,
                   "cat", "/deps/package-lock.json")  # fmt: skip
    return found.stdout.decode() if found.returncode == 0 else None


def _run_install(spec: InstallSpec, files: dict[str, bytes], volume: str) -> tuple[ExecResult, str | None]:
    profile = PROFILES["install"]
    timeout = min(spec.timeout_seconds, profile.max_seconds)
    # A fresh volume belongs to root; hand it to the sandbox user first, with no network.
    _must(
        docker("run", "--rm", "--network", "none", "--user", "0", "--cap-drop", "ALL", "--cap-add", "CHOWN",
               "--mount", f"type=volume,src={volume},dst=/deps", IMAGE, "chown", f"{UID}:{UID}", "/deps"),
        "could not prepare the dependency volume",
    )  # fmt: skip
    options = [
        *_hardening(profile, timeout),
        "--network", REGISTRY_NETWORK,
        "--mount", f"type=volume,src={volume},dst=/deps",
        "--env", f"HTTPS_PROXY={EGRESS_PROXY}", "--env", f"https_proxy={EGRESS_PROXY}",
    ]  # fmt: skip
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, content in files.items():
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(content), 0o644
            archive.addfile(info, io.BytesIO(content))
    with Container(options, timeout) as container:
        if spec.ecosystem == "python":
            container.upload(buffer.getvalue())
            argv = ["python", "-m", "pip", "install", "--no-cache-dir", "--only-binary", ":all:",
                    "--disable-pip-version-check", "--target", "/deps", "-r", "requirements.txt"]  # fmt: skip
        else:
            container.upload(buffer.getvalue(), "/deps")
            argv = ["npm", "install", "--prefix", "/deps", "--ignore-scripts", "--no-audit", "--no-fund"]
        result = container.run(argv, ".", {"npm_config_cache": "/tmp/npm"}, timeout)
        if not result.ok:
            return result, None
        size = docker("exec", container.name, "du", "-sm", "/deps").stdout.split()
        if size and int(size[0]) > MAX_DEPENDENCY_MB:
            result.exit_code = 1
            result.stderr += f"\nDependencies take {int(size[0])} MB; the limit is {MAX_DEPENDENCY_MB} MB."
            return result, None
        lock = docker("exec", container.name, "cat", "/deps/package-lock.json")
        return result, lock.stdout.decode() if lock.returncode == 0 else None


def audit(spec: AuditSpec, tar: bytes) -> ExecResult:
    profile = PROFILES["install"]
    options = [
        *_hardening(profile, 180), "--network", REGISTRY_NETWORK,
        "--env", f"HTTPS_PROXY={EGRESS_PROXY}", "--env", f"https_proxy={EGRESS_PROXY}",
    ]  # fmt: skip
    wanted = ["requirements.txt"] if spec.ecosystem == "python" else ["package.json", "package-lock.json"]
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name in wanted:
            if (content := _tar_file(tar, name)) is not None:
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(content), 0o644
                archive.addfile(info, io.BytesIO(content))
    argv = (
        ["pip-audit", "-r", "requirements.txt", "--format", "json", "--progress-spinner", "off",
         "--disable-pip", "--no-deps"]
        if spec.ecosystem == "python"
        else ["npm", "audit", "--json", "--package-lock-only"]
    )  # fmt: skip
    with Container(options, 180) as container:
        container.upload(buffer.getvalue())
        return container.run(argv, ".", {"npm_config_cache": "/tmp/npm", "XDG_CACHE_HOME": "/tmp"}, 180)


def build_and_check_image(spec: ImageSpec, tar: bytes) -> ImageResult:
    """Build the generated application's image, start it without internet, and probe its health check."""
    for path in (spec.dockerfile, spec.context):
        check_relative_path(path)
    _check_env(spec.env)
    source = _tar_file(tar, str(PurePosixPath(spec.dockerfile)))
    if source is None:
        raise ValueError(f"{spec.dockerfile} is missing")
    check_dockerfile(source.decode(errors="replace"))
    run_id = uuid.uuid4().hex[:12]
    tag, network, app, database = (f"devforce-{k}-{run_id}" for k in ("app", "net", "run", "pg"))
    with _install_guard:
        if docker("buildx", "inspect", BUILDER).returncode != 0:
            _create_builder()
    with tempfile.TemporaryDirectory() as folder:
        with tarfile.open(fileobj=io.BytesIO(tar)) as archive:
            archive.extractall(folder, filter="data")
        root = Path(folder)
        trust = _trust_extra_ca(root / spec.dockerfile)
        built = docker(
            "buildx", "build", "--builder", BUILDER, "--load", "--tag", tag, "--label", LABEL,
            "--build-arg", f"HTTPS_PROXY={EGRESS_PROXY}", "--build-arg", f"https_proxy={EGRESS_PROXY}",
            *trust, "--add-host", f"{_egress_host()}={_egress_address()}",
            "--file", str(root / spec.dockerfile), str(root / spec.context),
            timeout=900,
        )  # fmt: skip
    output = _tail(built.stderr)
    if built.returncode != 0:
        return ImageResult(built=False, output=output)
    profile = PROFILES["python"]
    try:
        _must(docker("network", "create", "--internal", "--label", LABEL, network), "network")
        env = dict(spec.env)
        if spec.with_postgres:
            password = uuid.uuid4().hex
            _must(
                docker("run", "--detach", "--rm", "--name", database, "--network", network, "--network-alias", "db",
                       "--label", LABEL, "--memory", "512m", "--pids-limit", "200", "--env", "POSTGRES_USER=app",
                       "--env", f"POSTGRES_PASSWORD={password}", "--env", "POSTGRES_DB=app", "postgres:17-bookworm"),
                "database",
            )  # fmt: skip
            env.setdefault("DATABASE_URL", f"postgresql+psycopg://app:{password}@db:5432/app")
            _wait_for(
                lambda: (
                    docker("exec", database, "pg_isready", "-h", "127.0.0.1", "-U", "app").returncode == 0
                ),
                40,
            )
        env_options = [part for key, value in env.items() for part in ("--env", f"{key}={value}")]
        _must(
            docker("run", "--detach", "--name", app, "--network", network, "--network-alias", "app", "--label", LABEL,
                   "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--memory", f"{profile.memory_mb}m",
                   "--pids-limit", str(profile.pids), "--cpus", str(profile.cpus), *env_options, tag),
            "could not start the application image",
        )  # fmt: skip
        status: list[int] = []

        def probe() -> bool:
            code = (
                "import urllib.request,urllib.error,sys\n"
                "try: r=urllib.request.urlopen(sys.argv[1],timeout=3).status\n"
                "except urllib.error.HTTPError as e: r=e.code\n"
                "print(r)"
            )
            found = docker("run", "--rm", "--network", network, "--cap-drop", "ALL", "--read-only", "--label", LABEL,
                           IMAGE, "python", "-c", code, f"http://app:{spec.port}{spec.health_path}")  # fmt: skip
            if found.returncode == 0:
                status[:] = [int(found.stdout.strip() or 0)]
            return bool(status) and status[0] < 400

        healthy = _wait_for(probe, spec.startup_seconds)
        logs = docker("logs", "--tail", "80", app)
        output += "\n--- application log ---\n" + _tail(logs.stdout + logs.stderr)
        return ImageResult(
            built=True, healthy=healthy, status_code=status[0] if status else None, output=output
        )
    finally:
        docker("rm", "--force", "--volumes", app, database)
        docker("network", "rm", network)
        docker("image", "rm", "--force", tag)


def _trust_extra_ca(dockerfile: Path) -> list[str]:
    """Make build steps trust EXTRA_CA. Only the throwaway copy of the Dockerfile changes."""
    if not EXTRA_CA:
        return []
    trust = (
        "COPY --from=devforce-ca ca.pem /etc/devforce-ca.pem\n"
        "ENV PIP_CERT=/etc/devforce-ca.pem NODE_EXTRA_CA_CERTS=/etc/devforce-ca.pem\n"
    )
    source = dockerfile.read_text()
    dockerfile.write_text(
        re.sub(r"(?im)^(\s*FROM\s+(?!scratch\b).*)$", lambda m: f"{m.group(1)}\n{trust}", source)
    )
    folder = dockerfile.parent / f".devforce-ca-{uuid.uuid4().hex[:8]}"
    folder.mkdir()
    shutil.copy(EXTRA_CA, folder / "ca.pem")
    return ["--build-context", f"devforce-ca={folder}"]


def _egress_host() -> str:
    return str(urlsplit(EGRESS_PROXY).hostname)


def _egress_address() -> str:
    """BuildKit gives RUN steps public name servers, which do not know the proxy, so its address is passed in."""
    code = "import socket,sys; print(socket.gethostbyname(sys.argv[1]))"
    found = docker("run", "--rm", "--network", REGISTRY_NETWORK, "--cap-drop", "ALL", "--label", LABEL,
                   IMAGE, "python", "-c", code, _egress_host())  # fmt: skip
    _must(found, "the registry proxy cannot be found")
    return found.stdout.decode().strip()


def _create_builder() -> None:
    """A BuildKit instance on the registry-only network, so RUN steps cannot reach anything else."""
    with tempfile.NamedTemporaryFile("w", suffix=".toml") as config:
        config.write('[log]\n  format = "text"\n')
        if EXTRA_CA:
            config.write(f'[registry."docker.io"]\n  ca = ["{EXTRA_CA}"]\n')
        config.flush()
        _must(
            docker("buildx", "create", "--name", BUILDER, "--driver", "docker-container",
                   "--buildkitd-config", config.name,
                   "--driver-opt", f"network={REGISTRY_NETWORK}",
                   "--driver-opt", f"env.HTTPS_PROXY={EGRESS_PROXY}", "--driver-opt", f"env.https_proxy={EGRESS_PROXY}",
                   "--driver-opt", "memory=2g"),
            "could not create the image builder",
        )  # fmt: skip


def _wait_for(check, seconds: int) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(1)
    return False


def remove_expired() -> int:
    """Remove containers whose request must be over, for example after a runner crash."""
    listing = docker(
        "ps", "--all", "--filter", f"label={LABEL}", "--format", '{{.Names}} {{.Label "devforce.expires"}}'
    )
    now, removed = time.time(), 0
    for line in listing.stdout.decode().splitlines():
        name, _, expires = line.partition(" ")
        if expires.isdigit() and int(expires) < now:
            docker("rm", "--force", "--volumes", name)
            removed += 1
    return removed
