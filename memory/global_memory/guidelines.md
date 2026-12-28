# Shared development guidelines

These apply to every agent and every project. Agents can read them and cannot change them.

- Prefer simple code that is easy to delete over clever code that is hard to change.
- Handle failures where they can be handled well. Do not hide them.
- Validate everything that comes from outside: requests, files, environment, other services.
- Never build SQL, commands or HTML by joining strings with input.
- Give names that say what a thing is. Write a comment only for what the code cannot show.
- Keep a change focused. Unrelated clean-up belongs in its own task.
- Store times in UTC with a time zone. Use decimals for money.
- Pin or bound the versions of dependencies, and add one only when it earns its place.
- Tests must be independent of each other and of the order in which they run.
