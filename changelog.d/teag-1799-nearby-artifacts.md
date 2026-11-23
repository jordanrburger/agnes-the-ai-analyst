### Added
- **Nearby artifacts: see which other artifacts already cover a topic.** With the
  `better_search` switch on and an embedding model configured, `agnes artifact nearby <id>`,
  the `artifact_nearby` MCP tool and `GET /api/artifacts/{id}/nearby` list the artifacts,
  Pages or sections closest to an artifact, one of its Pages (`--page`) or one section
  (`--heading`), with a coverage score, the matched section pairs and the call that opens
  each place. It reuses the search's section index and never calls a model; only artifacts
  the caller may read are compared, and the source itself is never a result. Pages need
  `artifact_knowledge_spaces`. See [Find nearby artifacts](/documentation/artifact-nearby).
