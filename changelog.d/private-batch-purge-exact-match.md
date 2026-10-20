### Fixed

- Marking a session private now deletes only the raw OTLP batches that carry exactly that session, found through an index, instead of every recent batch whose body merely contained the session id as text. A user can no longer delete other people's raw telemetry by marking a very short session id private, and the purge no longer reads every raw batch body of the retention window.
- A telemetry batch whose session belongs to someone else and was marked private by either person is no longer kept as a raw batch.
