### Changed
- **Corporate memory's per-group access tier now says Automatic / Optional,
  matching `/admin/access`.** The "Group access" matrix in the Create/Edit
  Memory Domain modals used to label the same grant tier `required` /
  `available` (the raw wire values) instead of the admin-facing words the
  unified Access page already uses — one control, two vocabularies. A memory
  item's own `is_required` ("required reading" — the agent must always load
  it) is a different axis and still says Required; only the domain-level
  grant tier moved.

### Fixed
- Publishing a contributed skill (`POST /api/admin/contributed-skills`,
  `agnes admin skill contribute`) now resolves the target group's name to an
  id once, up front, instead of doing a bespoke name lookup fused into the
  grant-write step — matching every other grant-issuing call site.
