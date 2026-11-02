### Fixed
- Contributing a skill to a group that does not exist (`agnes admin skill contribute --group`,
  the `contribute_skill` MCP tool, `POST /api/admin/contributed-skills`) now answers 422 naming
  the groups you can use, and publishes nothing; before, it published the skill with no grant.
- Setting a service account's artifact audience (`agnes admin artifacts audience --groups`) now
  refuses a group id that does not exist with 422 `unknown_group`, instead of storing it.
- `POST /api/admin/grants` and `agnes admin grant batch` answer 404 `resource_not_found` for a
  grant on a collection, agent, collection file, store item, MCP source or knowledge digest that
  does not exist, and a refused batch now lists every item that names a missing resource, not
  only the first one or none.
- Deleting a collection removes its grants, so the Access page no longer lists them under the
  collection's raw id.
