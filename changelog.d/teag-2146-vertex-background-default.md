### Added
- **A switch to run the chat command line's background work on the latest Haiku on Vertex AI.**
  `chat.vertex_background_default` (`chat_vertex_background_default`, off, in `/admin/server-config`
  under Chat) makes `claude-haiku-5-5` the model for work such as reading a fetched web page whenever
  `chat.vertex_background_model` is blank. Until now a blank setting left the command line's own default,
  `claude-sonnet-4-5@20250929`, which answers 404 in a project that has not enabled it. A saved
  `chat.vertex_background_model` still wins, and the latest Haiku must be enabled in the project.
