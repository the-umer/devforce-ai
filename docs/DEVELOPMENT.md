# Development

You need Python 3.12, Node.js 22 and Docker.

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -e . --group dev   # needs pip 25.1 or newer
(cd frontend && npm ci)
```

## Tests

| What | Command | Needs |
|---|---|---|
| Unit tests | `pytest tests/unit` | nothing |
| Everything | see below | Docker |
| Style and types | `ruff check . && ruff format --check . && mypy backend agents tools orchestration memory sandbox database evaluation/*.py` | nothing |
| Dashboard types | `cd frontend && npx tsc --noEmit` | nothing |
| Browser | `cd frontend && npx playwright install chromium && npx playwright test` | `./devforce demo` with no account created yet |

Integration tests use a real database, a real sandbox and real git. Only the models' answers are prepared. Tests whose service is missing are skipped, so look at the number of skipped tests.

```bash
./devforce demo                               # provides the proxy network and builds the sandbox image
docker run -d --name devforce-testdb -p 127.0.0.1:5433:5432 \
  -e POSTGRES_USER=test -e POSTGRES_PASSWORD=test postgres:17-alpine

export RUNNER_TOKEN=local-tests RUNNER_URL=http://localhost:8090
export TEST_DATABASE_URL=postgresql+psycopg://test:test@localhost:5433/devforce_test
uvicorn sandbox.execution.runner:app --port 8090 &
pytest -n 4
```

The tests empty the database named in `TEST_DATABASE_URL`. They refuse one without "test" in its name.

## Prepared replies

A scenario in `tests/scenarios` lists what each agent does: `when: backend_developer/work/T-003/1` means agent, purpose, task and attempt, and `*` matches anything. Set `SCRIPTED_SCENARIO` to use one. Everything produced this way is labelled in the database and in the dashboard.

## Database changes

Change the models, then run `alembic revision --autogenerate --head core@head -m "what changed"`, and read the result before you use it. A test compares models and migrations. Tables for later phases are on a separate branch called `extensions`.

## Networks that inspect encrypted traffic

If your company's proxy replaces certificates, copy its root certificate to `sandbox/docker/extra-ca.crt` before you build. It is ignored by git.
