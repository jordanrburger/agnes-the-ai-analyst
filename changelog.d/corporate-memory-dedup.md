### Fixed
- **`POST /api/memory` no longer creates a duplicate knowledge item for an
  exact or near-verbatim resubmission.** The manual/admin-seed creation
  endpoint used to insert a brand-new row on every call with no check
  against the existing catalog, unlike the other two corporate-memory
  ingestion paths (the `CLAUDE.local.md` collector and the session-transcript
  verification detector), which both already reject a duplicate before
  inserting. A repeated or reworded submission of the same fact now returns
  the existing item (`duplicate: true` in the response) instead of growing
  the catalog with noise.
