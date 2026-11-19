### Changed
- **Chat on Vertex AI now runs the command line's background work on the latest Haiku by default.**
  `chat.vertex_background_default` is on, so a blank `chat.vertex_background_model` resolves to
  `claude-haiku-5-5` instead of the command line's own default, which answers 404 in a project that has
  not enabled it. A saved `chat.vertex_background_model` still wins, the latest Haiku must be enabled in
  the project, and turning the switch off restores the previous behavior.
