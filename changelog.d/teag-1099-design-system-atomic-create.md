### Fixed

- **A design system whose first bundle fails no longer stays behind empty.** `agnes design-system register` and the MCP `design_system_create` with a `bundle` delete the design system they just created when the bundle is refused, and a fork or a starter-system import whose bundle cannot be stored removes the new row again, so a corrected retry is no longer refused with `409 slug_taken`. Creating, renaming or forking a design system with an empty or whitespace-only name now answers `422`; names are trimmed.
