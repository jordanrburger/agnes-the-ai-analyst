### Removed
- **BREAKING** **The legacy corporate memory extraction pipeline is gone.** The `CLAUDE.local.md` collector
  (the `corporate-memory` job and `POST /api/admin/run-corporate-memory`), the transcript verification
  detector (the `session-processor:verification` scheduler row) and the `next-action-mining` job no longer
  exist, whether or not `corporate_memory_v2` is on, and their queued runs are marked failed on upgrade. The
  `memory-curator` detection-policy profile is no longer seeded; one an instance already has stays as an inert,
  admin-editable agent. The rebuilt corporate memory captures lessons through session analysis instead.
  Existing knowledge items stay; only the paths that created them automatically are removed.
- **BREAKING** **Memory mining is gone**: the `/me/memory-mining` consent page, the "Run memory mining" button
  on `/admin/studio/suggestions`, `GET`/`POST /api/studio/memory-mining/consent` and
  `POST /api/admin/memory-mining/run`. An Alembic revision drops the `memory_mining_consent` table.
- **BREAKING** **`POST /api/memory/admin/detection-dry-run` and the "How detection works" panel on
  `/admin/corporate-memory` are removed.** The detection-run history stays at
  `GET /api/memory/admin/detection-runs`.
- **BREAKING** **The `corporate_memory` settings only the removed pipeline read are gone** from
  `/admin/server-config`: `sources` (`claude_local_md`, `session_transcripts`), `confidence`,
  `extraction.sensitivity_check`, `extraction.contradiction_check`, `contradiction_detection` and
  `entity_resolution`. A value already saved under one of them is ignored. `extraction.model`,
  `approval_mode`, `auto_publish_min_confidence`, `distribution_mode` and `notify_on_new_items` stay.
- **BREAKING** **The `SCHEDULER_VERIFICATION_DETECTOR_INTERVAL`, `SCHEDULER_VERIFICATION_SCHEDULE` and
  `SCHEDULER_CORPORATE_MEMORY_INTERVAL` environment variables are no longer read**, and
  `GET /api/health/detailed` no longer reports a `session_pipeline` check, which only measured the
  verification detector.
