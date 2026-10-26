### Added

- A data app's detail page offers **Discuss in Agnes**, opening a normal, full-tool chat conversation already seeded with which app it is about — the same entry point artifacts already have. The conversation shows a **Discussing: <app name>** line linking back to the app's detail page, the same way an artifact conversation names the artifact. Building or redeploying the app from that conversation still needs owner or Admin access, exactly as it does everywhere else.

### Removed

- A data app's detail page no longer offers **Open in your local AI**. Now that **Discuss in Agnes** works for everyone without any local setup, the clipboard hand-off prompt for an analyst's own Claude Code session was redundant — anyone with the `agnes` CLI can still ask their own session to look up and pull an app's data directly.
