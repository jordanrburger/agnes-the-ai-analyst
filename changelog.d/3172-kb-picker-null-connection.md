### Fixed
- **Edit Keboola Table no longer opens on an unrelated project for a table registered without one.** The project picker now preselects `Instance-level Keboola (legacy)` for such a table, or the default project where the legacy choice is not offered, so Discover and List tables query the project that actually serves it. A table with its own project still opens on that project.
