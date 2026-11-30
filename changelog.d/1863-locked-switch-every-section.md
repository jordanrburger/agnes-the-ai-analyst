### Fixed
- **Saving a locked switch names its lock in every section.** `artifacts.enabled`,
  `data_apps.enabled` and `data_apps.allow_same_origin` sent through
  `agnes admin config apply` or `POST /api/admin/server-config` are now refused
  with `422 switch_locked` and the switch's lock reason, as
  `agents.inbound_triggers.enabled` already was, instead of a generic "cannot be
  changed here". The refusal now covers every section, so a switch locked later
  cannot be saved by mistake.
