### Added
- An agent's owner can add a note to its notebook (`POST /api/v1/agents/{agent_id}/memories`, `agnes agent memory add`), change the text of an active note (`edit` action, `agnes agent memory edit`) and bring a removed note back (`restore` action, `agnes agent memory restore`). The memory list and update responses are now typed in the OpenAPI schema.
