### Fixed
- **The store upload dry-run now refuses a plugin whose served name (`<name>-by-<username>`) is over 64 characters.**
  It returns the same `plugin_name_too_long` 400 the real upload does, instead of reporting the bundle as publishable.
  `POST /api/store/entities/dryrun` accepts the optional `name` field the real upload takes, so the name you will
  publish under is the one measured; without it the manifest name is used.
- **The "Rename this plugin first." hint is no longer appended when the owner's username alone leaves no room for a plugin name.**
- **The store upload dry-run now refuses a name that is not a valid plugin name (`invalid_name_format`), like the real upload.**
  This closes a path-traversal hole: a `name` field or manifest name such as `../../x` reached the throwaway bake tree unchecked.
