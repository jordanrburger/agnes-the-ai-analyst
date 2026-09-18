### Added
- **`/admin/issues` now shows which reports the support mirror gave up on, and
  can release them.** A report the outbound sender stamped permanently
  (`external_error`) leaves the send queue and nothing puts it back on its own,
  so until now a misclassified failure parked it out of sight for good. The
  queue marks such a row **Parked** and the detail drawer's new **External
  tracker** panel shows the tracker's refusal verbatim, alongside a Clear
  control wired to `POST /api/admin/issues/{id}/unlink-external`.
- **Clearing stays deliberate.** The Clear button ships disabled, nothing
  prefills or defaults the required `reason`, and it stays disabled until an
  admin writes one — clearing hands the report's status back to the local
  Resolve, and the reason is the only thing the audit row
  (`issue.external_unlinked`) can say about why.

### Changed
- The "Tracked as …" banner on `/admin/issues` points at that panel instead of
  telling a web-only admin to go and run `agnes admin issue unlink`.
