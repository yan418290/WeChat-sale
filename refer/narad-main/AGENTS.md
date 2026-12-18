# Narad Agent Instructions

Before changing code or product behavior:

1. Read `memory/index.md`.
2. Read any routed `memory/areas/*.md` files relevant to the task.
3. Read relevant `user_stories/*.md` files.
4. If `memory/`, `user_stories/`, or `artifacts/` is missing in a new clone or
   regenerated workspace, bootstrap it before calling the build complete.

During work:

- Use `rtk` before shell commands.
- Keep source code as the source of truth.
- Keep CLI, web UI, and tests aligned with `narad.store`.
- Do not touch the real `~/.narad/narad.db` in tests; use `NARAD_HOME` and
  `NARAD_DB`.
- Update repo memory when a durable decision, workflow, data rule, or gotcha
  changes.

Before final response:

- Run `rtk uv run pytest`.
- Run `rtk uv run ruff check .`.
- Confirm that repo memory/user-story changes are included when behavior or
  project conventions changed.
