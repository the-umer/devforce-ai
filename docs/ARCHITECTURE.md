# Architecture

## The parts

| Part | Job |
|---|---|
| Dashboard (`frontend/`) | The web page. Next.js, talks only to the API |
| API (`backend/`) | Accounts, projects, decisions, live updates. FastAPI |
| Worker (`orchestration/worker.py`) | Runs the workflows and the agents. LangGraph |
| Runner (`sandbox/execution/runner.py`) | Runs agent code in closed containers. The only part that can use Docker |
| Egress proxy (`sandbox/execution/egress.py`) | Lets dependency installs reach the package registries and nothing else |
| PostgreSQL | Everything that must not be lost |
| Qdrant | A searchable copy of project memory. If it is missing, PostgreSQL text search is used |
| Redis | Wakes the worker sooner. Nothing is stored in it |

```mermaid
flowchart LR
  Owner --> Dashboard --> API --> PostgreSQL
  Worker --> PostgreSQL
  Worker --> Models[Model provider]
  Worker --> Qdrant
  Worker --> Runner --> Sandbox[Closed containers]
  Runner -. installs only .-> Egress --> Registries[Package registries]
```

## The agents

Each agent is a folder in `agents/` with its instructions, its tools, the paths it may write and the form of its report. `agents/contracts.py` defines every report as a Pydantic model. A report that does not fit goes back to the agent with the reasons.

| Agent | May write | Kind of model |
|---|---|---|
| Manager | nothing | planning |
| Requirement Analyst | `docs/requirements` | planning |
| Software Architect | `docs/architecture`, `contracts` | planning |
| Backend Developer | `backend` | coding |
| Frontend Developer | `frontend` | coding |
| Database Engineer | `backend`, `docs/database` | coding |
| Code Reviewer | nothing | review |
| QA Engineer | test folders and test files | review |
| Debugging Engineer | `backend`, `frontend`, `tests` | debugging |
| Security Engineer | nothing | review |
| DevOps Engineer | Docker files, CI workflows, deployment guide | coding |
| Documentation Engineer | `README.md`, `CHANGELOG.md`, `docs` | coding |

In an existing repository, where folders have other names, developers may write source files anywhere, within the paths of their approved task.

Agents never talk to each other directly. They receive an assignment from the Manager and report back to the Manager, and every message is saved.

## Two workflows inside each other

**The project** (`orchestration/graphs/project_graph.py`) goes: prepare, understand the request, ask if something essential is missing, write requirements and architecture, plan, wait for approval, build, check quality, validate, wait for acceptance.

**Each task** (`orchestration/graphs/task_graph.py`) goes through its own checks:

| Kind of task | Steps after the work is done |
|---|---|
| Code | evidence, code review, testing |
| Tests | testing. A fault in the product goes to the Debugging Engineer |
| Security | scanners and audit. A finding is fixed, reviewed and audited again |
| Deployment files | evidence, which builds and starts the container, then code review |
| Documents and reproduction | evidence |

"Evidence" is a program, not a model: files exist, nothing protected was touched, no secrets were added, the code compiles, types check, migrations run up and down on a real PostgreSQL, tests pass, documented endpoints exist. A model cannot talk its way past it.

If a check fails, the task goes back with the reasons. After three attempts it goes to the owner, who gives advice or gives the task up.

## Dependencies between tasks

The Manager's plan is checked by `orchestration/routing/plan_rules.py` before the owner sees it: no circles, every requirement covered, every agent within its area, and no two tasks that can run at the same time may write the same files. Independent tasks then run in parallel, each on its own branch and in its own copy of the code. Finished tasks are merged into an integration branch. `main` changes only when the owner accepts the result.

## Surviving a crash

LangGraph saves a checkpoint in PostgreSQL after each step, and each model reply and tool result is saved as it happens. A worker claims work for 90 seconds at a time and renews the claim. If it dies, the claim runs out and another worker continues from the last saved step. Model providers and the sandbox can be unreachable: work waits and tries again, up to six times, and then the project pauses with the reason.

## Memory

| Level | Holds | Seen by |
|---|---|---|
| Project | Requirements, decisions, code overview, bugs, finished tasks | Agents working on that project |
| Agent | Lessons from tasks that passed their checks | The same agent, in projects of the same owner |
| Global | Engineering guidelines, in `memory/global_memory/guidelines.md` | All agents |

Everything that looks like a credential is removed before it is saved.

## Adding things

- **A model provider:** implement `LLMProvider` in `agents/llm/`, register it in `registry.py`, add prices to `pricing.py`.
- **A tool:** define it with an input model and a check in `tools/`, add it to `TOOLS` in `tools/gateway.py`, and list it for the agents that need it.
- **Meetings and calls:** see [NEXT_PHASES.md](NEXT_PHASES.md).
