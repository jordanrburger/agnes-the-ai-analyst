### Fixed
- `POST /api/admin/grants` and `agnes admin grant batch` answer 404 `resource_not_found` for a
  grant on a semantic model, design system, memory domain curation or decision rights whose id
  does not exist, instead of storing a grant that names nothing.
