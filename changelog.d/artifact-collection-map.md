### Added

- Readers can open a collection navigation tree or a full-screen visual map, find their current Artifact or Page, and follow the hierarchy with their own access shown.
- Collection maps show locked direct members by title with the appropriate access step, while keeping their contents and descendants private. Existing filtered collection indexes keep their current behavior.
- Authors can choose whether the map starts open; readers can always show or hide it independently of the collection header and document menu.
- Navigation metadata is also available to authored HTML scripts. Document contents and live data keep their independent access rules.

### Internal

- The map ships behind the default-off `artifact_collection_map` rollout and reuses the existing React Flow and ELK dependencies.
