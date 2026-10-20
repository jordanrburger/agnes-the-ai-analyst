### Fixed
- **Marking a session private no longer stalls telemetry ingest for everyone.**
  The search for the session's raw export batches used to run inside the
  request, in the transaction that holds the session's lock, so on a busy
  instance one mark could block every OTLP request and exhaust the API's
  database pool. The mark now commits at once and a worker job
  (`private-session-batch-purge`) deletes the batches in the background, one
  session at a time per instance.
- **Marking a session private deletes only that session's raw batches.** It
  deletes the raw OTLP batches stored with a reference to exactly that session
  of that user, instead of every recent batch whose body merely contained the
  session id as text, so a user can no longer delete other people's raw
  telemetry by marking a very short session id private. A raw batch is one
  unit, so a batch a shared collector sent for several people's sessions is
  deleted, or not stored, whole when one of them is private. Batches stored before
  this release carry no session references; for those the old text match still
  runs, limited to the marking user's own batches, until the 7-day raw-batch
  retention removes them. Records in a form the server does not recognise
  cannot be tied to a session and stay until retention too. Instances with more
  than 1 GiB of raw-batch rows build the new index by hand (the migration logs
  the statement).
- **A private session leaves no raw copy behind.** A telemetry batch is no
  longer kept raw when a session it carries belongs to someone else, or
  produced no recognised events, and that session was marked private, nor when
  it carries recognised records of a session that does not exist yet and so
  could not be found by a later privacy request.
