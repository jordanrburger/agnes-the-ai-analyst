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
  instead of "not exported yet, retry shortly" — also when `sessions.include_chat`
  is off, where "turn it on" would have been the answer and no remedy at all. A file
  exported before this change stays readable but is labelled frozen, and the
  session pipeline never processes a file under a system identity's directory
  again — not even after a processor version bump, and not through the upload
  endpoint's one-shot usage pass either — so the leftovers cannot feed the usage
  rollups or the verification detector a second time; the sweep's candidate query
  drops such sessions before its cap, so a busy drafter cannot starve an older
  analyst session out of the sweep. Existing summary rows age out of the listing's
  default 7-day window on their own.
- **Nor do they reach the two corpora that read `chat_sessions` directly.** The
  conversation-corpus export (`GET /api/admin/conversations/corpus` and the push
  sink) and the chat-corpus facet extraction behind `/admin/session-analysis` page
  through `list_completed_between`; a session owned by a seeded system identity is
  now left out in that query itself — in SQL, not on the returned rows, so a
  resumable walk can never be handed a page made only of plumbing with nothing to
  advance its watermark past. The push sink's late-feedback sweep carries the same
  predicate in its own query, and the direct-id record builder it hands ids to
  refuses such a session itself — and fails the run closed rather than guessing
  when the owner lookup errors — so a thumbs-up filed against Agnes talking to
  itself cannot smuggle the conversation back in. On the Postgres side the test is
  `users.kind = 'system'` or the canonical e-mail list; the frozen DuckDB side
  matches the list. One paid LLM call per drafter session per prompt version stops
  with it.
