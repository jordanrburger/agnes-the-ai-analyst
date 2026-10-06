### Fixed

- A non-admin who created a collection can now download its knowledge artifact, matching the sync manifest that already lists it. Before, `GET /api/knowledge/artifacts/{corpus_id}/download` answered 403 for an owner without a group grant, so `agnes pull` exited 1 and `agnes update` reported `[error] pull`.
