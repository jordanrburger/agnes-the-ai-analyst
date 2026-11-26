### Internal
- The image build keeps the downloaded embedding models cached when `src/ingest/embeddings.py` changes. The model list moved to `src/ingest/builtin_models.py`, so the step now depends only on that file, the two package `__init__.py` files, the dependency lock and the step's own command. A code edit no longer re-downloads about 2.3 GB of weights and gives every VM a new layer to pull.
