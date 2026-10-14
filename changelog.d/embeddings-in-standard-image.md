### Changed
- **The standard image now ships the `embeddings` extra, with the model's
  weights baked in.** Session-analysis topic clustering now works on every
  instance without the `-rich` image, and the default model loads with no
  network access. Expect about 1 to 1.2 GB more image. The worker holds about
  600 MB more memory once it embeds for topic clustering. Only Docling
  (layout-aware office parsing) still needs `-rich`. See `docs/DEPLOYMENT.md`
  → *The `-rich` image variant*.
- **Collections search is hybrid (semantic + lexical) on every instance.**
  On the standard image it used to be lexical-only, so result ranking changes.
  The API process loads the embedding model the first time someone searches a
  Collection and holds about 600 MB more memory from then on. Files indexed
  before the upgrade get their vectors from a new `corpus-chunks-embed` job that
  runs every 15 minutes, with no re-ingest. A typical library of 10,000 chunks
  catches up within two to four hours.

### Internal
- `torch` and `torchvision` come from the PyTorch CPU index on Linux. This
  drops 15 CUDA packages and about 3.7 GB from any image that installs
  `embeddings` or `docling`. No server uses a GPU.
