### Added

- A hosted data app's detail page offers **Discuss in Agnes**, behind an off-by-default rollout switch, opening a normal, full-tool chat conversation already seeded with which app it is about — the same entry point artifacts already have. The conversation shows a **Discussing: <app name>** line linking back to the app's detail page, the same way an artifact conversation names the artifact. The entry point and the conversation are both visible to anyone who can already edit the app — its owner, a collaborator, or an Admin whose reach extends to it — never only the owner or a global Admin, and never for a linked (externally hosted) app or for a caller without chat access.

### Removed

- A data app's detail page no longer offers **Open in your local AI**. Now that **Discuss in Agnes** works for everyone without any local setup, the clipboard hand-off prompt for an analyst's own Claude Code session was redundant — anyone with the `agnes` CLI can still ask their own session to look up and pull an app's data directly.
