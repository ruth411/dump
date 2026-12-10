<!-- tracker:start -->
## Task tracker

This project's tasks, notes and progress live in `.tracker/` and are managed with the `tracker` command (run `tracker help` for everything). The user watches it live in Tracker.app, so keep it up to date as you work:

- **Before starting:** run `tracker list` to see open work and `tracker show TASK-n` for details.
- **When you start a task:** `tracker start TASK-n`. **When it's finished:** `tracker done TASK-n` (or `tracker review TASK-n` if the user should check it first). Use `tracker todo TASK-n` to put one back.
- **New work, bugs or follow-ups you find:** `tracker add "Title" -d "details" --priority high --labels bug` (priorities: critical, high, medium, low).
- **Progress, decisions and blockers:** `tracker comment TASK-n "what you did / found"`.
- **Longer write-ups** (designs, investigations, how-tos): `tracker page add "Title" --stdin <<'EOF'` … `EOF`. Update one with `tracker page update PAGE-n --stdin`.
- Put the task ID in branch names and PR titles (e.g. `task-12-fix-login`) so pull requests link to the task.
- Always use the `tracker` command; don't edit files in `.tracker/` directly.
<!-- tracker:end -->

## Git workflow (project rules — these override the tracker note above)

- **Work directly on `dev`.** Do not create task or feature branches. Changes reach `main` only through a `dev` → `main` pull request; never commit to `main`.
- Put the task ID in commit messages and PR titles instead of branch names (e.g. `TASK-12: Fix login`).
- **Never commit plan or design documents** (`docs/superpowers/`, which is git-ignored). Record decisions in the tracker as task comments or pages.
- Don't commit `.tracker/` or `epics/`; they are local-only.
