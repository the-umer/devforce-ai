# DevForce AI

DevForce AI builds software with a team of twelve specialised agents. You describe what you want. The team writes the requirements, designs the system, writes the code, reviews and tests it, fixes what fails, checks its security and documents it. You approve the plan before any code is written, and you accept the result at the end.

It can build a new application, add a feature to a project you already have, or find and fix a bug.

## Start

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) with at least 6 GB of memory (Settings, Resources) and about 10 GB of free disk space.

```bash
./devforce demo
```

Open the address it prints, create your account, and make a project. The demonstration needs no key and costs nothing. The agents' replies are prepared, so every project builds the same small notes service, but the tools, the tests and the checks are real.

For your own projects:

1. Get an API key from Anthropic (https://platform.claude.com), Google (https://aistudio.google.com/apikey) OpenRouter (https://openrouter.ai/keys) or NVIDIA (https://build.nvidia.com, free for trying things out).
2. Run `./devforce key anthropic`, `./devforce key google`, `./devforce key openrouter` or `./devforce key nvidia`, and paste the key. It is saved in `.env` on your computer.
3. Run `./devforce start`.

The agents use Claude Opus 5.6 with an Anthropic or OpenRouter key, Gemini Helium with a Google key, and Nemotron 3 Ultra with an NVIDIA key. The last key you save decides. To switch back, run the command again and press Enter without a key. The `MODEL_` lines in `.env` choose other models, or mix them. Google may use what is sent on its free tier to improve its products, and the free tier allows few requests, so larger projects need billing turned on.

The default model, Claude Opus 5.6, needs an Anthropic account that keeps requests for 30 days. If yours has zero data retention, set the `MODEL_` lines in `.env` to `anthropic:claude-opus-5-5`.

The first start downloads and builds for several minutes. The first account you create is the owner's, and registration closes after it.

## Make something

**A new application.** Choose New project and describe it in your own words. The more you say about who uses it and what must not go wrong, the better the plan will be.

**A change to an existing project.** Put a copy of its folder into `imports`, or add a GitHub token to `.env` and give the repository's name. Your original is only read. The changes are made on a separate branch.

**A bug.** Describe what happens and what should happen instead. The team first writes a test that shows the bug, then fixes the cause.

After that:

- The plan comes to you first. Approve it, or say what to change.
- The board shows each task moving through its checks. A task counts as completed only when they have passed.
- You are asked when a file of yours would be deleted or mostly replaced, when a task still fails after three attempts, and before the spending limit is passed. The limit is $10 per project unless you change it.
- At the end you see which requirements are met and what the tests said. Accept the result, or say what is missing.
- Download the project as a zip file, or let it prepare a pull request on GitHub.

You can pause, resume or cancel at any time. If your computer restarts, work continues where it stopped.

## Commands

| Command | What it does |
|---|---|
| `./devforce start` | Builds and starts everything |
| `./devforce demo` | The same without a model, in a separate database |
| `./devforce stop` | Stops everything and keeps your data |
| `./devforce status` and `logs` | Shows what is running and what it says |
| `./devforce evaluate` | Measures the agents on seven benchmark projects. It costs money and asks first |
| `./devforce backup` | Saves the database and the project files into `backups` |
| `./devforce uninstall` | Deletes everything it made. It asks first |

## What to know before you rely on it

- Agents make mistakes. The checks catch many of them, not all. Read what you ship, above all where money, personal data or access rights are involved.
- Nothing is ever deployed. The DevOps agent prepares containers and a deployment guide, and you decide what to do with them.
- Your project's text and code go to the model provider that you configured. They go nowhere else.
- Agent code runs in closed containers without internet access. [docs/SECURITY.md](docs/SECURITY.md) says what that protects and what it does not.
- The agents have been tested with prepared replies. Their quality with real models has not been measured until you run `./devforce evaluate`.

## More

- [Architecture](docs/ARCHITECTURE.md): how it works
- [Security](docs/SECURITY.md): what is protected, and how
- [Evaluation](docs/EVALUATION.md): what is measured, and how
- [Development](docs/DEVELOPMENT.md): changing DevForce AI itself
- [Next phases](docs/NEXT_PHASES.md): meetings and calls
