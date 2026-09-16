### Added
- **Suggested-action chips are now measured.** Sending a suggestion the chat
  offered records a `chat.next_action.accept` usage event (which chip, which
  turn, edited or not, model- or memory-sourced — never the reader's own words);
  `GET /api/admin/telemetry/next-actions` and `agnes admin usage next-actions`
  report offered / accepted / edited per source. Postgres-only (typed 501 on
  DuckDB). Spec: `docs/superpowers/specs/2026-09-16-next-actions-memory-loop-design.md`.
- **Corporate memory can suggest the next step.** A knowledge item carries
  *follow-ups* — prompts that apply to typed catalog refs (`table:`, `metric:`,
  `glossary:`, `document:`) — authored in the admin item editor, through
  `PATCH /api/memory/admin/{id}` or `agnes admin memory edit --follow-up`. After
  an answer whose `sources` block cites one of them, the web chat offers at most
  one as a third chip with a provenance badge, filtered by the memory bundle's
  visibility rules and the reader's query reach.
- **Accepted suggestions feed the memory review queue.** The daily
  `next-action-mining` worker job proposes a pending knowledge item (source
  `chat_follow_up`) for every cited source where three different readers took
  the same follow-up in the last 90 days; an admin approves it and the chat
  starts serving it. Never auto-published. A manual enqueue may pass
  `{"min_distinct_users": 1}` to exercise the path on a small instance.
