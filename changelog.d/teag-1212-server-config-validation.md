### Fixed
- **Setting typos are refused instead of silently saved.** Server configuration now rejects unknown top-level keys in MCP, voice and access-policy settings, while still allowing old unknown keys to be removed with `null`. Automatic memory audience hints must be a list containing only `org-wide` and `team`; invalid hints are refused before saving.
