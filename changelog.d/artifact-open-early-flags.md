### Changed
- **An artifact's subpages and their comments appear sooner when it opens.**
  The artifact read with `include=viewer` now carries `has_pages`, `is_space`,
  `knowledge_spaces_enabled` and `space_reader_enabled`, so the viewer starts
  the page list and the all-pages comments read without waiting for the page
  context, and the artifact page fetches the instance's Artifact settings in
  its first script.
