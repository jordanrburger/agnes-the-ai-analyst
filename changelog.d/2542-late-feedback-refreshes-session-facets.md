### Fixed

- Session analysis: a thumbs-up/down landing after a conversation was
  analysed now refreshes its stored verdict. Feedback is reconciliation
  Rule 1 — the highest-precedence signal there is — but it moves neither
  `chat_sessions.last_message_at` nor `conversation_end`, so a late thumb
  satisfied neither revisit mechanism and the dashboard kept reporting the
  model's original outcome, including for conversations the user had
  explicitly marked as failures. A second, feedback-ordered cursor now
  re-decides those rows after each walk. It makes no LLM call: the
  transcript has not changed, so the verdict is reconciled in place from
  what the row already stores.
- Session analysis: a conversation's facets can no longer be reverted to a
  pre-feedback verdict by an extraction that was already in flight when the
  thumb arrived.

### Internal

- `session_facets` gains `llm_failure_type` / `llm_failure_detail`
  (migration 0123), the model's own failure verdict kept beside the
  reconciled one so re-reconciling a stored row matches a fresh extraction.
