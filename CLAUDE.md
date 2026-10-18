# Pokemon Card Collection Tracker

## Documentation Rule

**Always keep the `documentation/` files in sync with any change made to the project. The `documentation/` is the source of thruth of this project.**

When you add, change, or remove anything — a feature, an endpoint, a DB column, a business rule, a tech choice, a folder or file — update the relevant doc file(s) before considering the task done:

| What changed | Doc file(s) to update |
|---|---|
| Folder structure, environments, request flow | `architecture.md` |
| DB tables, columns, relationships, business rules | `data-model.md` |
| Tech stack or library choice | `decisions.md` |
| User-facing behavior, validation rules | `features.md` |
| Future possibilities | `ideas.md` |

Do not update docs as a separate follow-up — do it in the same step as the code change.

## Python Tooling Rule

**Always use `uv` for one-off Python commands inside the `backend/` folder** (scripts, dependency management) — never `pip`, `python`, or `python3` directly.

- Run scripts: `uv run python script.py`
- Install dependencies: `uv add <package>`
- Sync dependencies: `uv sync`
- Generate a migration: `uv run alembic revision --autogenerate -m "..."` (see `documentation/decisions.md`'s "Schema Migrations")

**The app itself runs via Docker, not `uv run uvicorn`/`uv run alembic upgrade head` directly.** `docker compose up` starts `db`, `backend`, and `frontend`; the backend container's `CMD` already runs `alembic upgrade head` then `uvicorn --reload` on every start, so migrations apply automatically — there's no separate manual step.

## No `run` Skill

**Never invoke the `run` skill in this project.** If you need to verify a change works, ask the user how they'd like it checked (e.g. which command to run, or manual testing on their end), or use the project's existing test suites/tooling directly instead.

## Frontend Development Rule

**When checking whether a frontend change works, check the running `frontend` container's logs (`docker compose logs frontend` / `docker compose logs -f frontend`) instead of running a local build.** The dev `frontend` container already runs `ng serve --poll 2000` with the project bind-mounted, so it rebuilds and reports compile errors on save — a separate local `ng build` is redundant and won't reflect the container's actual state.
