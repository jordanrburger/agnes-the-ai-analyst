# ADR 0017: The thematic group of Artifacts is called a Space, not an Artifact Collection

Status: accepted (2026-11-03, product owner decision before the rollout of `artifact_knowledge_spaces`)

The concept that connects independently shared Artifacts under one Home Page and a navigation map was built as an "Artifact Collection". Before it reached any customer it was renamed to **Space** (Czech **Prostor**) on every surface: UI labels, REST paths and fields, the `agnes artifact space` CLI group, the `artifact_space_*` MCP tools, the rollout switches, audit actions, the app-state tables and the artifact transfer archive, whose format moved to schema 3.

"Collection" already names the Library's sets of Documents, which can be granted, searched and mirrored from SharePoint. Two kinds of collection with different access rules kept being confused in the UI, in agent prompts and in conversation, and "Use the full name when distinguishing it" did not hold in practice. The feature switch and the space-model decision of the knowledge-map proposal already said "space". Space is a generic word, which the glossary normally avoids, but Agnes has no other Space: the sandbox template is a workspace and a team's channel is a conversation space, and both are listed under _Avoid_ in the glossary entry. Code identifiers keep the `artifact_space` qualifier, so a bare "space" never appears in an API name.

## Considered options

- **Keep "Artifact Collection"** and rely on the qualifier. Rejected: the qualifier was dropped in everyday use and the two concepts collided.
- **Hub, Folder or Book.** Rejected: Hub and Folder suggest storage and inherited access, which membership deliberately does not grant; Book suggests a fixed linear order.
- **Rename only the visible labels.** Rejected: the feature was unreleased, so a full rename cost one migration and one archive schema bump, while leaving two names in code and API would cost every future reader.

## Consequences

An instance that had `artifact_collection_reader` or `artifact_collection_map` turned on keeps them on: configuration reads and writes map the old keys to `artifact_space_reader` and `artifact_space_map` in every layer, so no operator action is needed. Archives exported before the rename (schema 2) are refused by a server that reads schema 3, and the reverse; both sides of a move must run the same release.
