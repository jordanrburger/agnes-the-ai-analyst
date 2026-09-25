### Fixed
- **A finished conversation left open in a tab, or one waiting on a question
  card, no longer counts against the per-user conversation cap.** Both used
  to hold a slot indefinitely — a question card for up to
  `chat.question_timeout_seconds` (30 min) — so three ordinary open tabs
  could refuse a 4th, unrelated question. The refusal banner never suggests
  deleting a *finished* conversation anymore — every conversation it can
  still name is genuinely running, so it invites waiting for one to finish,
  or deleting it.
