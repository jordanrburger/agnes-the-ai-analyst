### Fixed
- **Restoring an old plugin version reports an overlong name clearly.** Versions baked with a plugin name over 64 characters now return `plugin_name_too_long` with guidance before staging any files. Restored names remain unchanged.
