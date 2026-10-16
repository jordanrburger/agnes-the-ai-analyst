### Fixed
- **Admins can edit and delete recipes in the web UI again.** A recipe page now
  offers admins **⋯ → Edit or delete recipe**, which opens
  `/admin/recipes/{id}`: title, description, status and SQL in one form, and
  deletion in its danger zone. The editor had been lost when the classic
  catalog page was retired. `GET` and `PUT /api/admin/recipes/{id}` now
  declare their response shape.
