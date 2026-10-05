### Fixed
- **Edit Keboola Table no longer opens on an unrelated project for a table registered without one.** The project picker now preselects `Instance-level Keboola (legacy)` for such a table, the project its sync actually reads, so Test connection probes the right project. A table with its own project still opens on that project.
- **Keboola Discover no longer lists another source's data.** On an instance whose main data source is not Keboola, Discover and List tables with no Keboola project selected used to query the main source; they now say to pick a Keboola project instead.
