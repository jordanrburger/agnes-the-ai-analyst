### Changed
- **The standard image now ships the `embeddings` extra, with the model's
  weights baked in.** Session-analysis topic clustering and hybrid
  (semantic + lexical) Collections search now work on every instance without
  the `-rich` image, and the default model loads with no network access.
  Expect about 1 to 1.2 GB more image. The process that first embeds holds about
  600 MB more memory: the worker for topic clustering, and the API process
  the first time someone searches a Collection. Only Docling (layout-aware
  office parsing) still needs `-rich`. See `docs/DEPLOYMENT.md` → *The
  `-rich` image variant*.

### Internal
- `torch` and `torchvision` come from the PyTorch CPU index on Linux. This
  drops 15 CUDA packages and about 3.7 GB from any image that installs
  `embeddings` or `docling`. No server uses a GPU.
