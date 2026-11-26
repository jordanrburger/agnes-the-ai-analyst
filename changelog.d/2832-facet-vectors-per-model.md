### Internal
- **Session facet vectors are stored per model.** The key of `session_facet_embeddings` now includes the embedding model, so the vectors of a new model can be built next to the ones that serve the active topic fit. While the transition switch is not ready (it is not yet), behaviour is unchanged: a re-embed under another model still replaces the old row.
