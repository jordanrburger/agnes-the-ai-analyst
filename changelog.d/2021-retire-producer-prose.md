### Fixed
- **`/admin/server-config` no longer describes an external producer that no longer
  exists.** The Document-extraction panel's help text said "this command is executed
  by the extraction worker process on the server" and explained how Terraform pins
  `producer.command`/`producer.module`, and a read-only extraction row could still
  explain itself as "the section a producer command line lives in" — both left over
  from external-producer mode, removed on 2026-08-31. No behavior changes:
  `_KNOWN_FIELDS['extraction']` has carried no `producer` leaf and
  `_EXTRACTION_ENV_LOCKS` has been empty since that removal, so nothing was ever
  accepted and dropped; only the prose was stale.
