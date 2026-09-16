### Fixed
- **The semantic drafter's own chat sessions no longer show up as analyst sessions.**
  The semantic-layer auto-draft sweep runs up to three headless
  `semantic-model-builder` sessions as the seeded `semantic-drafter@system.local`
  identity every 55 minutes, and the chat-to-sessions bridge (`sessions.include_chat`)
  materialized each one exactly like a person's conversation — dozens of
  "Semantic Drafter" rows a day at `/admin/sessions`, counted in its KPIs and users
  dropdown, rolled into usage, and handed to the corporate-memory verification
  detector as if an analyst had said it. A session owned by a seeded system identity
  (`is_system_identity`) is now never exported: the kill/archive hooks, the pipeline
  sweep and the on-demand transcript viewer all refuse it in the one writer they
  share, and the transcript route answers a typed `chat_transcript_system_identity`
  instead of "not exported yet, retry shortly". A file exported before this change
  stays readable but is labelled frozen; existing summary rows age out of the
  listing's default 7-day window on their own.
