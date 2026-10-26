### Fixed
- **A table, data package, memory domain or data app that is not shared with
  you no longer reveals its name.** The 403 `not_shared:<kind>:...` answer of
  `GET /api/catalog/tables/{table_id}`, `GET /api/data-packages/{slug}` (and
  `/detail`) and the "Not shared with you yet" page on `/catalog/t/{id}`,
  `/catalog/p/{slug}`, `/memory/d/{slug}` and `/apps/detail/{slug}` now carry
  the id or slug you opened, not the object's name, so a guessed id no longer
  maps to a name. `GET /api/memory/domains/{slug}` answers
  `access_denied:memory_domain:<slug>` instead of the domain's internal id, a
  table citation in chat (`GET /api/chat/citation`) names the cited id, and
  the 403 on `/admin/data-packages/{pkg_id}` links to the package's catalog
  page only when you can read the package. The page still says the object
  exists and offers the request for your admin; `docs/RBAC.md` records which
  routes tell "not shared" apart from "not found".
