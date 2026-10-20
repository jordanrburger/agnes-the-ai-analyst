### Fixed

- Marking a session private now deletes only the raw OTLP batches stored with a reference to exactly that session of that user, instead of every recent batch whose body merely contained the id as text, so a user can no longer delete other people's raw telemetry by marking a very short session id private. Batches stored before this release carry no session references; for those the old text match still runs, limited to the marking user's own batches, until the 7-day raw-batch retention removes them. Instances with more than 1 GiB of raw-batch rows build the new index by hand (the migration logs the statement).
- A telemetry batch is no longer kept raw when a session it carries belongs to someone else, or produced no recognised events, and that session was marked private.
