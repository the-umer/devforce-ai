# Evaluation

`./devforce evaluate` lets the agents work on seven projects and measures what comes out. It uses the models in your `.env` and costs real money. It says the most it can cost, and asks before it starts. By default that is $5 for each project.

```bash
./devforce evaluate --only rest_api bug_fix   # some of them
./devforce evaluate --budget 3                # spend less
```

Reports are written to `evaluation/results`, as a table to read and as JSON with all raw counts.

**No benchmark has been run yet.** This folder contains results only after you run one. The evaluation itself was tested with prepared replies. Those runs are called "rehearsal" and say nothing about the agents.

## The projects

| Name | Type |
|---|---|
| `rest_api` | Simple REST API |
| `crud` | CRUD application |
| `auth` | Authentication system |
| `database_app` | Database-backed application |
| `full_stack` | Full-stack application |
| `bug_fix` | Bug in an existing repository |
| `feature` | Feature for an existing repository |

Each has hidden tests that the agents never see. The tests themselves are tested: a correct solution passes them, and the untouched repository fails them.

A stand-in owner approves plans and results, answers questions with "choose what fits best", and refuses more money. Every decision other than plan and result counts as a human intervention.

## The twelve measures

| Measure | How it is computed |
|---|---|
| Task completion rate | Tasks that passed all checks, of all tasks |
| Requirement interpretation accuracy | Wishes in the request that the written requirements contain, found by keywords |
| Task routing accuracy | Expected specialists that got the building work. Unexpected ones count as mistakes |
| Code review defect detection | Four changes with a planted defect are shown to the reviewer, and one correct change to see false alarms |
| Test generation quality | Up to ten mistakes are planted in the finished code. How many do the agents' own tests notice? |
| Test pass rate | Hidden tests passed |
| Debugging success rate | Tasks that needed the Debugging Engineer and then succeeded |
| Time to completion | Average for completed projects |
| Cost per task | All model spending divided by succeeded tasks. Prices are estimates from the list in `agents/llm/pricing.py` |
| Human interventions | Decisions beyond plan and result |
| Failure recovery rate | Tasks with a failed attempt that succeeded in the end |
| Security findings | What the Security Engineer reported, including what was then fixed |

A measure without data says "not measured" instead of showing a number.

## How far to trust the numbers

Seven projects and five review cases are few, and models do not give the same answer twice. A difference between two runs can be chance. Compare several runs before you decide something, and read the failures: they say more than the averages.
