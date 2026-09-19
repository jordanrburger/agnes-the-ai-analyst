### Added
- **`/admin/issues` now shows which reports the support mirror gave up on, and
  can return them to the queue.** A report the outbound sender stamped
  permanently (`external_error`) leaves the send queue and nothing puts it back
  on its own, so a misclassified failure left an operator with no way to see
  that the report had never reached support, or why. The queue marks such a row
  **Parked** and the detail drawer's new **External tracker** panel shows the
  tracker's refusal verbatim, alongside a Clear control wired to the existing
  `POST /api/admin/issues/{id}/unlink-external`.
- **Clearing stays deliberate.** The Clear button ships disabled, nothing
  prefills or defaults the required `reason`, and it arms only from what an
  admin has typed - clearing releases the report and its comment thread from
  the tracker and returns both to the outbound queue, and the reason is the
  only thing the audit row (`issue.external_unlinked`) can say about why.

### Changed
- The "Tracked as ..." banner on `/admin/issues` points at that panel instead
  of telling a web-only admin to go and run `agnes admin issue unlink`.
