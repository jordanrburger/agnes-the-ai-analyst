### Fixed
- **`agnes doctor` can now show a broken support mirror.** The bundle gains a
  `support_mirror` section naming whichever of `AGNES_SUPPORT_INTAKE_URL` /
  `AGNES_SUPPORT_INTAKE_SECRET` / `AGNES_SUPPORT_CUTOVER_AT` stops reports
  leaving the instance, and what each one is for — including an intake URL
  that is set but is not a usable https URL (no scheme, or no host), which
  the send path refuses before it reaches a tracker. Its
  `status` carries the verdict, so a consumer scanning section statuses
  cannot read a green bundle on a half-configured mirror. The two support secrets join the presence list
  beside it, so a secret under the 32-character floor reads as set there and
  refused here rather than silently absent in both. Values are never
  collected, as everywhere else in the bundle.
- **The new-instance doctor checks the support mirror.** A seventh check,
  `support-mirror`, on `POST /api/admin/doctor/new-instance`,
  `agnes admin doctor --new-instance` and the post-deploy smoke test.
  Nothing configured is `info`, everything configured is `ok`, and only a
  half-configured mirror — reports accepted, none forwarded, reporters told
  nothing is wrong — is a `warning`. Never `error`, so an instance that
  deliberately mirrors nowhere does not fail its deploy gate. The bundle and
  the check grade on one shared verdict and cannot disagree.
- **The support-sync worker no longer queries for reports it may not send.**
  An unset or unparseable `AGNES_SUPPORT_CUTOVER_AT` means "mirror no
  report", so the report phase is skipped outright and says so on the job
  row instead of asking Postgres every tick for rows the configuration
  forbids. The comment phase is untouched: it never consults a cutover, so
  an instance that lost its cutover still retries reporter follow-ups on
  reports that already filed.

### Internal
- The `support-sync` scheduler row and the worker handler read one predicate,
  `support_config.outbound_can_reach_tracker()`, instead of each restating
  the same two-credential condition.
- `test_comments_still_run_when_reports_use_their_whole_slice` drives the
  worker's phase boundary with a controlled clock instead of sleeping against
  `time.monotonic()`. It had ~49 ms of slack in a 100 ms budget, which a
  loaded merge-queue runner erases; it now proves the same thing exactly, and
  still kills the mutation it exists for.
