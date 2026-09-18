### Fixed
- **Chat configured for a Vertex multi-region (`eu`) now reaches Vertex at
  all.** A configured region was turned into a hostname in two places, and
  both composed `eu-aiplatform.googleapis.com` — not a host Vertex serves. The
  multi-regions have their own endpoint namespace
  (`aiplatform.eu.rep.googleapis.com`), which the global host answers with
  `501 UNIMPLEMENTED` when asked for a `locations/eu` path, so the failure
  looked like the region being unsupported rather than the URL being wrong.
  The pinned Anthropic SDK has the same gap: it builds the correct host for
  `us` but the broken one for `eu`, which reached auto-title, vision OCR and
  the readiness probes even where the broker was right. One function now
  decides the host for all of them. `global` and every real region are
  unchanged.
