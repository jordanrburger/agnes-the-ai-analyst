### Internal
- **Groundwork for moving an instance to another built-in embedding model without losing search while the new vectors are built.** Adds the serving-model state and a Collections vector table keyed by model; nothing uses them until the other sources (corporate memory, artifact sections, session facets) hold vectors per model too, so no instance changes behaviour yet.
