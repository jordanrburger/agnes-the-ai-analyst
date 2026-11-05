### Fixed
- **Instances that had the Artifact Collection reader and map switched on keep them on after the Space rename.**
  The old `features.artifact_collection_reader` and `features.artifact_collection_map` keys are read as
  `features.artifact_space_reader` and `features.artifact_space_map` in the static config and the overlay
  (a new key in the same layer wins), saves store the new names, and the config export shows only them.
