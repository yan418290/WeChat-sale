# Data Model Memory

status: active

## Current Tables

- `organizations`
- `contacts`
- `interactions`
- `tasks`
- `tags`
- `contact_tags`
- `contact_affiliations`
- `organization_tags`
- `search_index` virtual FTS5 table

## ID Policy

Use SQLite integer primary keys for v1. Earlier discussion considered short
ordered IDs, but the accepted choice was to keep v1 simple with integer IDs.

## Organization Names

Organization names are trimmed before lookup and insert. `--company "Acme "` and
`--company "Acme"` should resolve to the same organization instead of creating a
duplicate or tripping the unique constraint.

Contact creation can attach to organizations by name or integer ID. Name-based
attachment may create the organization if it is missing. ID-based attachment
requires an existing active organization and must not be combined with a company
name.

## Contact Affiliations

`contacts.organization_id` is the current primary company pointer.
`contact_affiliations` stores other organizations connected to a contact for
warm-intro context. Each row is just contact, organization, `is_current`, optional note, timestamps, and
soft delete. Existing current companies are backfilled as current affiliations.

## Search

Narad uses one unified FTS5 table, `search_index`, rather than one FTS table per
entity. Normal tables are the source of truth. Store functions update the search
index when creating or completing records.

`narad search-reindex` rebuilds the index from source tables.

## Source And Channel

Contacts have `source`, a text field for where the relationship originated:

- `linkedin`
- `twitter`
- `tea shop`
- `referral`
- `conference`

Interactions have `channel`, a text field for where that specific note/event
happened:

- `call`
- `email`
- `whatsapp`
- `linkedin`
- `twitter`
- `in-person`

Keep these as text fields in v1. Do not add a separate channels table until
there is a real filtering, autocomplete, or reporting need.

## Soft Delete Columns

Main tables include `deleted_at` even though delete commands are not implemented
yet. This keeps future archive/delete behavior straightforward.

## Due Dates

Task due input supports:

- `today`
- `tomorrow`
- `next week`
- `YYYY-MM-DD`
