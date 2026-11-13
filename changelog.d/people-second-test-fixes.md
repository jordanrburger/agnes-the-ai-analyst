### Fixed
- The settings review warns when a switch is saved on while a switch it needs is off (Capabilities without People, People or Directory sync without the Directory), in the same words the API gives; saving through `POST /api/admin/server-config` and `agnes admin config apply` returns the same warning.
- An admin sees the same agents in a unit's list and the reporting lines as the unit's header counts.
- `agnes admin directory sync run`, the REST answer and the MCP tool say which permission to grant when the only people left are blocked on it, and no longer advise running it again.
- A refusal to place an agent (`agent_unit_*`, `agent_parent_invalid`, `agent_backup_invalid`, `people_disabled`) carries `error` and `message` like every other People refusal, and keeps `code` on the agent routes.
- Downgrading and upgrading the directory sync migration again no longer leaves an empty `admin-edits` source behind.
