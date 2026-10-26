### Fixed
- **The Marketplace and the Library no longer list a built-in plugin whose feature is off.** While the Agent
  Wallet, artifacts or hosted data apps are switched off, `agent-wallet`, `artifact-publisher` and
  `data-app-builder` are left out of the Marketplace listing and its category counts
  (`GET /api/marketplace/items`, `agnes marketplace search`, MCP `marketplace_search`), the Library and the
  admin person page's "What their Library shows", the skills list (`GET /api/v2/marketplace/skills`) and
  knowledge search. Their detail (`agnes marketplace detail`, MCP `marketplace_detail`) and install
  (`POST /api/marketplace/curated/{marketplace_id}/{plugin_name}/install`, which answered 409 before)
  answer 404 `plugin_not_found`, and `agnes library show|add|remove` answer `not_found`, as for a plugin an
  admin disabled; uninstalling (`DELETE` on the same path) still works. They were shown as in the stack although they were never delivered; they appear again as
  soon as the feature is switched on.
