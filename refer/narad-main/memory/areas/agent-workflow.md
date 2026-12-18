# Agent Workflow Memory

status: active

## Startup Checklist

Before modifying Narad, read:

1. `AGENTS.md`
2. `memory/index.md`
3. Relevant routed files under `memory/areas/`
4. Relevant files under `user_stories/`

If any of `memory/`, `user_stories/`, or `artifacts/` is missing in a new Narad
workspace, recreate the structure before considering the task complete.

## Final Checklist

Before reporting completion:

- Run `rtk uv run pytest`.
- Run `rtk uv run ruff check .`.
- Keep `.pre-commit-config.yaml` and installed git hooks aligned with the checks.
- Update memory/user stories when behavior, durable decisions, data rules, or
  workflow expectations changed.

## Reason For This Note

The initial build shipped runnable code before repo-local memory was
bootstrapped. That was incorrect for this repo's working conventions. This note
exists so future agents treat local memory as part of the deliverable, not as
optional documentation.
