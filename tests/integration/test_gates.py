"""The checks that decide about completion, on real files in the real sandbox."""

import json
import subprocess

import pytest

from agents.contracts import AcceptanceCriterion
from database.models.enums import TestState
from orchestration.nodes import gates
from sandbox.execution.client import SandboxClient

pytestmark = pytest.mark.docker


def gate(root, base="HEAD", **options):
    defaults = {
        "workflow": "new_app",
        "write_paths": ["**"],
        "expected_outputs": [],
        "criteria": [],
        "sandbox": SandboxClient(),
    }
    return gates.GateInput(root=root, base_commit=base, **(defaults | options))


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "README.md").write_text("start\n")

    def run(*args: str) -> None:
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(["git", *identity, *args], cwd=root, check=True, capture_output=True)

    run("init", "-q")
    run("add", "-A")
    run("commit", "-qm", "start")
    return root


def write(root, files):
    for name, content in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(content)


NEXT_APP = {
    "frontend/package.json": json.dumps({
        "name": "web", "private": True, "scripts": {"build": "next build", "test": "vitest run"},
        "dependencies": {"next": "16.5.3", "react": "19.3.1", "react-dom": "19.3.1"},
        "devDependencies": {"typescript": "5.9.3", "@types/react": "19.3.4", "@types/node": "22.19.0", "vitest": "5.1.2"},
    }),
    "frontend/tsconfig.json": json.dumps({
        "compilerOptions": {"strict": True, "noEmit": True, "jsx": "react-jsx", "module": "esnext", "moduleResolution": "bundler",
                            "lib": ["dom", "esnext"], "target": "ES2022", "skipLibCheck": True, "esModuleInterop": True,
                            "isolatedModules": True, "resolveJsonModule": True, "allowJs": True, "incremental": True,
                            "plugins": [{"name": "next"}]},
        "include": ["**/*.ts", "**/*.tsx"], "exclude": ["node_modules"],
    }),
    "frontend/next-env.d.ts": '/// <reference types="next" />\n',
    "frontend/app/layout.tsx": "export default function L({ children }: { children: React.ReactNode }) { return <html lang='en'><body>{children}</body></html>; }\n",
    "frontend/app/page.tsx": "import { total } from '../lib/total';\nexport default function P() { return <p>{total([1, 2])}</p>; }\n",
    "frontend/lib/total.ts": "export const total = (n: number[]): number => n.reduce((a, b) => a + b, 0);\n",
    "frontend/lib/total.test.ts": "import { expect, test } from 'vitest';\nimport { total } from './total';\ntest('adds up', () => { expect(total([1, 2])).toBe(3); });\n",
}  # fmt: skip


def test_a_next_js_frontend_is_type_checked_built_and_tested(repo):
    write(repo, NEXT_APP)
    evidence = gates.Evidence()
    request = gate(repo)
    changed = gates.check_changes(request, evidence)
    gates.check_code(request, evidence, changed, tests_required=True)
    assert evidence.passed, evidence.failures()
    names = " ".join(c["name"] for c in evidence.checks)
    assert (
        "Type check in frontend" in names
        and "Production build in frontend" in names
        and "vitest:frontend" in names
    )

    write(repo, {"frontend/lib/total.ts": "export const total = (n: number[]): string => n.length;\n"})
    broken = gates.Evidence()
    gates.check_code(request, broken, changed, tests_required=True)
    failed = {c["name"] for c in broken.checks if not c["passed"]}
    assert {"Type check in frontend", "Production build in frontend", "Tests vitest:frontend"} <= failed


def test_missing_tests_are_not_a_pass(repo):
    write(repo, {"app.py": "x = 1\n"})
    evidence = gates.Evidence()
    gates.check_code(gate(repo), evidence, ["app.py"], tests_required=True)
    assert not evidence.passed and "not_executed" in evidence.failures()


def test_a_suite_that_runs_nothing_is_not_executed(repo):
    write(repo, {"test_x.py": "import pytest\n\n\n@pytest.mark.skip\ndef test_x():\n    pass\n"})
    evidence = gates.Evidence()
    (result,) = gates.run_suites(gate(repo), evidence, required=True)
    assert result.state == TestState.NOT_EXECUTED and not evidence.passed


def test_secrets_conflicts_and_protected_files_are_caught(repo):
    key = "AKIA" + "ABCDEFGHIJKLMNOP"
    write(repo, {"a.py": f'k = "{key}"\n', "b.py": "<<<<<<< ours\n", ".env": "X=1\n"})
    evidence = gates.Evidence()
    gates.check_changes(gate(repo), evidence)
    failed = {c["name"] for c in evidence.checks if not c["passed"]}
    assert failed == {
        "No protected file was touched",
        "No secrets in the changes",
        "No unresolved merge conflicts",
    }
    assert key not in evidence.failures()


def test_criteria_by_command_file_and_test(repo):
    write(repo, {"app.py": "print('ok')\n", "test_app.py": "def test_greets_by_name():\n    pass\n"})

    def make(number, check, target):
        return AcceptanceCriterion(id=f"AC-{number}", text="t", check=check, target=target)

    criteria = [
        make(1, "command", "python app.py"), make(2, "command", "python missing.py"), make(3, "command", "curl http://x"),
        make(4, "file_exists", "app.py"), make(5, "file_exists", "../../etc/passwd"),
        make(6, "test", "greets by name"), make(7, "test", "never written"),
    ]  # fmt: skip
    request = gate(repo, criteria=criteria)
    evidence = gates.Evidence()
    gates.check_criteria(request, evidence, gates.run_suites(request, gates.Evidence(), required=True))
    assert [c["passed"] for c in evidence.checks] == [True, False, False, True, False, True, False]
