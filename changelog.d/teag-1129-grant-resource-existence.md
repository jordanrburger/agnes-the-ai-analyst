### Fixed
- `POST /api/admin/grants` answers 404 `resource_not_found` for a grant on a semantic model,
  design system, memory domain curation or decision rights whose id does not exist, instead of
  storing a grant that names nothing; `POST /api/admin/grants:batch` (`agnes admin grant batch`)
  refuses such a batch with 422 `grant_batch_refused`, listing each of those items as a 404
  `resource_not_found`.
