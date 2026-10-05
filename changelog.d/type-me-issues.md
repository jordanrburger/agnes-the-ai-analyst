### Internal
- Typed `GET /api/issues/mine` with a `response_model` (`IssueQueueEnvelope`,
  shared with the already-typed `GET /api/admin/issues`), pinned by a contract
  test that checks the typed row carries exactly the repository row's keys and
  values.

### Changed
- `GET /api/issues/mine` now always answers a `categorizes` field: `true` or
  `false` for whether the Category column can ever fill on this instance, the
  same answer the "My reports" page already renders with.
