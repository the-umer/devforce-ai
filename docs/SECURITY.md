# Security

DevForce AI runs code that a language model wrote, and that model reads text from strangers: repositories, comments, error messages. The design assumes that an agent can be tricked. What an agent may do is therefore decided by programs around it, never by its instructions.

## What an agent cannot do

| Not possible | Because |
|---|---|
| Run a program on your computer | All code runs in containers. The worker has no other way to run agent commands |
| Use a shell | Commands are a program from a short list with arguments. The list is checked twice, by the gateway and by the runner |
| Reach the internet from its code | Sandbox containers have no network. Only dependency installs can reach the package registries, through a proxy that refuses everything else |
| Read your keys | Keys are never in a sandbox, a prompt or a tool result |
| Leave the project folder | Paths are resolved, and links that point outside are refused |
| Change `.git` or `.env` | They are protected for every agent |
| Push, publish or deploy | There is no such tool. A pull request is made only when you click for it, on a new branch |
| Get around a rule by asking a colleague | Every call is checked against the agent that makes it. The Manager has no writing tools at all |
| Approve its own request | Only a signed-in owner can decide |

Containers run without root rights or capabilities, with a read-only system, and with limits on memory, processor, number of processes, disk space and time. They are removed after each command.

## What needs your approval

The plan, deleting a file that a task did not create itself, replacing most of a file you already had, changing a file outside the approved task, more attempts for a failing task, more money, and accepting the result.

An approval is for exactly one action. If the content, the file or the agent is different afterwards, you are asked again. All decisions are saved with time and comment, and cannot be edited.

## Secrets

Keys live only in `.env`. Files that seem to contain a credential are refused, and credentials are removed from logs, tool results and memory. This works by recognising the form of common keys. A password that looks like an ordinary word is not recognised, so do not put passwords into a project request.

## What is not covered

- **The runner controls Docker,** and whoever controls Docker controls the computer. That is why the runner has no keys and no database, reaches only the package registries, accepts only fixed kinds of requests, and needs a token.
- **Containers share the system's kernel.** A flaw in the kernel or in Docker could let code escape. On a Mac, Docker runs in a virtual machine, which adds a second wall. On a Linux server, use a separate machine for the runner.
- **Packages from public registries can be harmful.** Installs skip the scripts of npm packages and use only ready-made Python packages, and known vulnerabilities are reported. A new, unknown attack is not found this way.
- **The model provider sees your code and text.**
- **The finished program is your responsibility.** Scanners and the Security Engineer find common problems, not all of them.

## Putting it on a server

The setup in this folder is for one computer and listens only on that computer. For a server, use HTTPS in front of the dashboard, and set `ENVIRONMENT=production` and `COOKIE_SECURE=true` in `.env`. In production mode the services refuse to start with weak secrets. Run the runner on a machine of its own.
