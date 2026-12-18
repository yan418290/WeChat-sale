# Source And Channel Change

date: 2026-05-04

## Summary

Narad now distinguishes relationship origin from interaction medium:

- `contacts.source`: where the relationship came from.
- `interactions.channel`: where a specific note/event happened.

Examples:

- Contact source: `linkedin`, `twitter`, `tea shop`, `referral`
- Interaction channel: `call`, `email`, `whatsapp`, `in-person`

## Implementation Notes

- Existing SQLite databases are upgraded by `db.init_db()` using `ALTER TABLE`
  when the columns are missing.
- FTS search includes contact source and interaction channel.
- CLI and web forms both expose the new fields.
