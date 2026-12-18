# CLI And Web Memory

status: active

## CLI

Primary commands:

- `narad init`
- `narad add org`
- `narad add contact`
- `narad add affiliation`
- `narad add note`
- `narad add task`
- `narad edit contact`
- `narad edit org`
- `narad list contacts`
- `narad list tasks`
- `narad today`
- `narad search`
- `narad show`
- `narad done`
- `narad search-reindex`
- `narad serve`

The command should be `narad`, not `narad-cli`.

`narad add contact` supports `--source` for relationship origin. It supports
either `--company` to find or create an organization by name, or `--company-id`
to attach to an exact existing organization. Do not pass both.
`narad edit contact` supports partial contact edits, including `--company-id`,
`--source`, `--tag` replacement, and `--clear-tags`.
`narad add affiliation` adds a non-current organization affiliation with optional
note. `narad edit org` updates organization fields and tags.
`narad add note` supports `--channel` for the interaction medium.

## Web UI

The local web UI is served by `narad serve` and defaults to
`http://127.0.0.1:8765`.

Current routes:

- `/`: Today dashboard
- `/contacts`: contact list, search, add contact form
- `/contacts/{contact_id}`: contact profile, tasks, timeline, add note/task
- `/contacts/{contact_id}/edit`: contact edit form post target
- `/tasks`: task list with status filter

The UI should stay compact and operational. Do not add a marketing landing page.
The contact create and edit forms capture source. The contact note form captures
channel.
