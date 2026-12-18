# Global Project Memory

status: active

## Product Shape

Narad is a lightweight personal CRM for one person. It should optimize for fast
capture, reminders, notes, search, and contact context instead of enterprise CRM
features.

## Stack

- Python package managed with `uv`
- CLI: Typer and Rich
- Database: SQLite via Python `sqlite3`
- Web UI: FastAPI, Jinja templates, and plain CSS
- Tests: pytest
- Lint: ruff

## Storage

Default runtime storage lives under `~/.narad/`:

- `~/.narad/narad.db`
- `~/.narad/backups/`
- `~/.narad/exports/`
- `~/.narad/logs/`

Tests and isolated runs should use `NARAD_HOME` and `NARAD_DB` instead of
touching the real user database.

## Design Constraints

- Keep the app local and boring unless a feature clearly earns complexity.
- Use integer primary keys for v1.
- Prefer raw SQL with a small store module over an ORM.
- Keep the CLI and web UI backed by the same store functions.
- Future sync, Turso, or cross-machine portability can be added later by
  migration rather than shaping v1 around it.
