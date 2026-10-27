### Fixed
- **`agnes content-system` commands name the reason when artifacts are off.** With artifacts
  turned off they printed `Error: None (HTTP 404)` and told you to list content systems with the
  same command; they now print `Error: artifacts_disabled (HTTP 404)`, like `agnes design-system`
  and the MCP tool `content_system_list`. `agnes content-system`, `agnes design-system` and the
  `agnes artifact` commands that name an artifact (`show`, `decision`, `watch`, `follow`, ...) no
  longer add their "no such content system / design system / artifact" hint to that error.
