### Internal
- Every artifact now owns a stored home page row with an id derived from the artifact id, guarded by database
  constraints and triggers, as the groundwork for page-aware comments and links. Nothing changes for users: page
  lists, exports and the live-pages switch behave as before. Deploy this release with the web service and workers
  stopped while the migration runs; `docs/artifacts.md` invariant ART-5.
