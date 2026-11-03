### Changed
- **BREAKING** **Artifact Collections are now called Spaces.** The renamed, still unreleased concept
  appears as Space in the artifact pages, the reader host, the `agnes artifact space` CLI group, the
  `artifact_space_*` and `artifact_spaces` MCP tools, the `/api/artifacts/{id}/space*` REST routes and
  the `artifact.space.*` audit actions. The rollout switches are now `features.artifact_space_reader`
  and `features.artifact_space_map`; an instance that had the old switches on keeps them on, because
  the old keys are read as the new names. The artifact transfer archive moves to schema 3, so archives exported before this release are
  refused with a re-export message. Library Collections are unchanged.
