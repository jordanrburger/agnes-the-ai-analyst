### Added
- With corporate memory and session analysis turned on, the chat's remember line offers **Suggest for everyone** next to **Save for me**: a fact you state in chat goes to your organization's reviewers as a proposal within minutes, and nothing is shared until a reviewer approves it.
- `PATCH /api/v1/agents/{agent_id}/memories/{memory_id}` accepts `{"action": "suggest"}`, and `agnes agent memory suggest` mirrors it. A suggested note has left the owner's notebook: every other action on it answers `409 memory_suggested`, and it can still be deleted.

### Changed
- `remember` with `scope: "organization"` no longer answers `501 organization_scope_unavailable` while corporate memory and session analysis are on: in chat it proposes the fact on the line, and from an agent sandbox it queues an unconfirmed suggestion that never counts as support for automatic approval.
- Reviewers see on each piece of a proposal's evidence whether the person confirmed it (`confirmed_by_user` in `GET /api/memory/proposals/{id}`).
- The admin signal list (`GET /api/memory/signals`, `agnes memory-admin signals list`) includes suggestions made in chat.

### Fixed
- Deleting a chat or a session transcript also removes the corporate-memory proposal evidence that quotes it, and recounts the proposal's support.
