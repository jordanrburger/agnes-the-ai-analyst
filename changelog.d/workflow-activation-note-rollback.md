### Added

- **Workflows: return to an earlier version, with a note.** Activating a version now records an optional note, shown beside the version. The readiness check lists the steps that changed against the active version, and an activation can refuse to go ahead if the active version changed since you looked. The Definition tab has an "Activate this version" action on every saved version. Available through the web page, `agnes workflow activate --note --expected-active`, the `workflow_activate` MCP tool and the API.
