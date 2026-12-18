# Personal CRM Loop

status: active

## Actors

- Single Narad user

## Goal

Keep track of people, companies, notes, and follow-ups with minimal friction.

## Preconditions

- Narad is initialized with `narad init`.
- The SQLite database is available at the configured path.

## Main Flow

1. User adds a contact and optional company.
2. User records where the relationship came from, such as LinkedIn, Twitter,
   coffee shop, referral, or conference.
3. User records notes from calls, meetings, emails, or messages, including the
   interaction channel when useful.
4. User creates follow-up tasks with due dates.
5. User runs `narad today` or opens the web UI to see overdue and due tasks.
6. User searches for people, companies, sources, notes, channels, or tasks.
7. User marks completed tasks done.

## Alternate Flows

- User can add an organization before adding contacts.
- User can attach a new contact to an existing organization by id.
- User can keep past or other organization affiliations for warm-intro context.
- User can create notes or tasks linked to a contact by name or id.
- User can edit contact details as the relationship changes.
- User can use `NARAD_HOME` and `NARAD_DB` for isolated databases.

## Business Rules

- The app is for one user; no auth, teams, permissions, or sharing in v1.
- Search should cover contacts, organizations, notes, tasks, and tags.
- Contact `source` means relationship origin.
- Interaction `channel` means where a specific event happened.
- Missing or ambiguous contact/org lookup should fail clearly instead of
  silently attaching to the wrong record.

## Implementation Notes

- CLI and web flows both call `narad.store`.
- FTS5 search is maintained by store functions.
- Tests must avoid touching `~/.narad`.

## Evidence

- `tests/test_store.py`
- `tests/test_cli.py`
- `tests/test_web.py`
