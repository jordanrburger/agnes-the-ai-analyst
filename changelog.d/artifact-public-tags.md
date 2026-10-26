### Added
- **Artifacts have public tags.** Everyone who can open an artifact sees its tags in the page header and can filter the list by them (the **Tags** filter, and tags on every row). An Editor changes them on the artifact's page with **Edit tags**, without publishing a new version; `agnes artifact summary <id> --keywords a,b` and the `artifact_set_summary` MCP tool do the same. A new version keeps the current tags unless it sends its own (an empty list removes them).

### Changed
- **Your private artifact tags are now called "My labels".** The list filter, the Display options, the artifact page and the CLI and MCP help use the new name; they stay private and are separate from the public tags. The earlier "Topic" filter is now **Tags**.
