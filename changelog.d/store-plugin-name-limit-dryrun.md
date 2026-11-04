### Fixed
- **The store upload dry-run now refuses a plugin whose served name (`<name>-by-<username>`) is over 64 characters.**
  It returns the same `plugin_name_too_long` 400 the real upload does, instead of reporting the bundle as publishable.
- **The "Rename this plugin first." hint is no longer appended when the owner's username alone leaves no room for a plugin name.**
