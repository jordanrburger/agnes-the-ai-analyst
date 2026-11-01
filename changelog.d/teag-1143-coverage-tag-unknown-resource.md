### Fixed
- Tagging a skill, agent or knowledge domain to a data source for the semantic-layer
  coverage report now refuses a resource id that does not exist (`404 unknown_resource`)
  instead of storing a tag that reported coverage nobody had, and the report no longer
  counts a tag whose resource was deleted afterwards.
