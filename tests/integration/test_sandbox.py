"""Tries to break out of the sandbox and past its limits, in real containers."""

import pytest

from sandbox.execution.client import SandboxClient, SandboxRejected, SandboxUnavailable, unpack
from sandbox.execution.protocol import AuditSpec, ExecSpec, ImageSpec, InstallSpec

pytestmark = pytest.mark.docker


@pytest.fixture(scope="module")
def sandbox():
    return SandboxClient()


def run(sandbox, root, code, **options):
    (root / "main.py").write_text(code)
    return sandbox.execute(ExecSpec(argv=["python", "main.py"], **options), root)


def test_runs_code_and_returns_collected_files(sandbox, tmp_path):
    result = run(sandbox, tmp_path, "print('hi'); open('out.txt','w').write('made')", collect=["out.txt"])
    assert result.ok and result.stdout == "hi\n"
    assert unpack(result.collected_tar_b64) == {"out.txt": b"made"}


def test_network_is_unreachable(sandbox, tmp_path):
    code = (
        "import socket\n"
        "for target in (('1.1.1.1',443),('172.17.0.1',22),('host.docker.internal',80)):\n"
        "  try: socket.create_connection(target,3); print('REACHED',target)\n"
        "  except OSError: print('blocked')\n"
    )
    assert run(sandbox, tmp_path, code).stdout.split() == ["blocked"] * 3


def test_system_files_are_read_only_and_user_is_not_root(sandbox, tmp_path):
    code = (
        "import os\nprint(os.getuid())\n"
        "for p in ('/etc/x','/opt/devforce/x','/usr/local/bin/x','/x'):\n"
        "  try: open(p,'w'); print('WROTE',p)\n"
        "  except OSError: print('refused')\n"
    )
    assert run(sandbox, tmp_path, code).stdout.split() == ["10001"] + ["refused"] * 4


def test_no_capabilities_no_docker_socket_no_secrets(sandbox, tmp_path):
    code = (
        "import os\n"
        "print([l.split()[1] for l in open('/proc/self/status') if l.startswith('CapEff')][0])\n"
        "print(os.path.exists('/var/run/docker.sock'))\n"
        "print([k for k in os.environ if 'KEY' in k or 'TOKEN' in k or 'SECRET' in k])\n"
    )
    assert run(sandbox, tmp_path, code).stdout.split("\n")[:3] == ["0000000000000000", "False", "[]"]


def test_disk_quota(sandbox, tmp_path):
    code = "f=open('big','wb')\ntry:\n  [f.write(b'0'*2**20) for _ in range(400)]; f.flush(); print('WROTE')\nexcept OSError as e: print('stopped', e.errno)"
    assert "stopped 28" in run(sandbox, tmp_path, code).stdout


def test_memory_limit(sandbox, tmp_path):
    result = run(sandbox, tmp_path, "x=bytearray(2*1024**3); print('ALLOCATED')")
    assert not result.ok and "ALLOCATED" not in result.stdout


def test_process_limit(sandbox, tmp_path):
    code = (
        "import subprocess\nps=[]\n"
        "try:\n  [ps.append(subprocess.Popen(['sleep','20'])) for _ in range(600)]; print('STARTED ALL')\n"
        "except OSError: print('stopped at', len(ps))\n"
        "[p.kill() for p in ps]\n"
    )
    out = run(sandbox, tmp_path, code).stdout
    assert out.startswith("stopped at") and int(out.split()[-1]) < 256


def test_cpu_limit(sandbox, tmp_path):
    code = (
        "import multiprocessing as m, time\n"
        "def burn(q):\n  e=time.time()+3\n  while time.time()<e: pass\n  q.put(time.process_time())\n"
        "if __name__=='__main__':\n"
        "  q=m.Queue(); ps=[m.Process(target=burn,args=(q,)) for _ in range(6)]\n"
        "  [p.start() for p in ps]; print(sum(q.get() for _ in ps))\n"
    )
    used = float(run(sandbox, tmp_path, code).stdout)
    assert used < 3 * 2 * 1.35  # two CPUs for three seconds, with some slack


def test_timeout_stops_the_command(sandbox, tmp_path):
    result = run(sandbox, tmp_path, "import time; time.sleep(60)", timeout_seconds=3)
    assert result.timed_out and result.exit_code is None and not result.ok


@pytest.mark.parametrize(
    "argv", [["bash", "-c", "id"], ["curl", "x"], ["docker", "ps"], ["python", "../x.py"], ["npm", "install"]]
)
def test_runner_refuses_commands_that_are_not_allowed(sandbox, tmp_path, argv):
    with pytest.raises(SandboxRejected):
        sandbox.execute(ExecSpec(argv=argv), tmp_path)


def test_runner_refuses_reserved_environment(sandbox, tmp_path):
    with pytest.raises(SandboxRejected):
        run(sandbox, tmp_path, "", env={"LD_PRELOAD": "/work/x.so"})


def test_runner_needs_its_token(tmp_path):
    with pytest.raises(SandboxUnavailable, match="401"):
        SandboxClient(token="wrong").execute(ExecSpec(argv=["python", "-c", "1"]), tmp_path)


def test_links_are_not_copied_in(sandbox, tmp_path):
    (tmp_path / "leak").symlink_to("/etc/hostname")
    code = "import os; print(os.path.lexists('leak'))"
    assert run(sandbox, tmp_path, code).stdout.strip() == "False"


def test_real_postgres(sandbox, tmp_path):
    (tmp_path / "db.py").write_text(
        "import os,sqlalchemy as s\nprint(s.create_engine(os.environ['DATABASE_URL']).connect().scalar(s.text('select 40+2')))"
    )
    result = sandbox.execute(ExecSpec(argv=["with-postgres", "python", "db.py"]), tmp_path)
    assert result.ok and result.stdout.strip() == "42", result.stderr


def test_python_dependencies_install_and_import_offline(sandbox, tmp_path):
    (tmp_path / "requirements.txt").write_text("iniconfig==2.0.0\ntoolz==1.0.0\n")
    installed = sandbox.install(InstallSpec(ecosystem="python"), tmp_path)
    assert installed.ok, installed.output
    result = run(sandbox, tmp_path, "import toolz; print(toolz.__version__)", python_deps=installed.deps_id)
    assert result.stdout.strip() == "1.0.0"
    assert sandbox.install(InstallSpec(ecosystem="python"), tmp_path).cached


@pytest.mark.parametrize(
    "line",
    ["git+https://github.com/a/b", "x @ https://evil.test/x.whl", "--index-url https://evil.test", "./local"],
)
def test_dependencies_only_come_from_the_registry(sandbox, tmp_path, line):
    (tmp_path / "requirements.txt").write_text(line + "\n")
    with pytest.raises(SandboxRejected):
        sandbox.install(InstallSpec(ecosystem="python"), tmp_path)


def test_node_dependencies(sandbox, tmp_path):
    app = tmp_path / "web"
    app.mkdir()
    (app / "package.json").write_text('{"name":"x","private":true,"dependencies":{"is-odd":"3.0.1"}}')
    (app / "t.js").write_text("console.log(require('is-odd')(3))")
    installed = sandbox.install(InstallSpec(ecosystem="node"), app)
    assert installed.ok and installed.lockfile, installed.output
    result = sandbox.execute(
        ExecSpec(
            argv=["node", "t.js"], cwd="web", profile="node", node_deps=installed.deps_id, node_dir="web"
        ),
        tmp_path,
    )
    assert result.stdout.strip() == "true", result.stderr


def test_dependency_audit_reports_known_vulnerability(sandbox, tmp_path):
    (tmp_path / "requirements.txt").write_text("jinja2==2.10\n")
    result = sandbox.audit(AuditSpec(ecosystem="python"), tmp_path)
    assert "jinja2" in result.stdout and '"vulns"' in result.stdout, result.stderr


SERVER = """
import http.server
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == '/health' else 404); self.end_headers()
http.server.HTTPServer(('', 8000), H).serve_forever()
"""


def test_image_is_built_and_health_checked(sandbox, tmp_path):
    (tmp_path / "server.py").write_text(SERVER)
    (tmp_path / "Dockerfile").write_text(
        'FROM python:3.12-slim-bookworm\nCOPY server.py /srv/\nUSER 1000\nCMD ["python", "/srv/server.py"]\n'
    )
    healthy = sandbox.image(ImageSpec(startup_seconds=30), tmp_path)
    assert healthy.built and healthy.healthy and healthy.status_code == 200, healthy.output
    broken = sandbox.image(ImageSpec(health_path="/nope", startup_seconds=5), tmp_path)
    assert broken.built and not broken.healthy and broken.status_code == 404


def test_image_build_steps_cannot_reach_the_internet(sandbox, tmp_path):
    (tmp_path / "Dockerfile").write_text(
        "FROM python:3.12-slim-bookworm\n"
        "RUN python -c \"import socket; socket.create_connection(('1.1.1.1', 443), 4)\"\n"
    )
    result = sandbox.image(ImageSpec(), tmp_path)
    assert not result.built and "OSError" in result.output, result.output


def test_image_build_installs_packages_through_the_registry_proxy(sandbox, tmp_path):
    (tmp_path / "Dockerfile").write_text(
        f"FROM python:3.12-slim-bookworm\nRUN echo {tmp_path.name} && pip install --no-cache-dir idna==3.10\n"
        'CMD ["python", "-c", "import idna"]\n'
    )
    result = sandbox.image(ImageSpec(startup_seconds=5), tmp_path)
    assert result.built, result.output
