### Fixed
- **`agnes artifact` commands no longer reject about one artifact in 64.**
  An artifact or share id could start with `-`, which the CLI read as an
  unknown option, so `agnes artifact access-requests list <id>` and the other
  commands taking an artifact failed with a usage error. New ids never start
  with `-`; an existing one can still be passed after `--`.
