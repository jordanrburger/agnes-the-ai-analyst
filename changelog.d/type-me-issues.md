### Internal
- Typed `GET /api/issues/mine` with a `response_model` (`IssueQueueEnvelope`,
  shared with the already-typed `GET /api/admin/issues`) — no wire-shape
  change, pinned by a contract test that diffs the typed row against the
  repository's own untyped dict.
