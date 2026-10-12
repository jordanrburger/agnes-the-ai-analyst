### Fixed
- **A memory check the model provider refuses to draft ends at once as
  `error`, not two hours later as `stale`.** A drafting request refused outright
  (an unsupported request, as with the schema fixed in #4110) used to be
  retried silently every tick until the stale sweep closed the evaluation, which
  showed as "Checks inconclusive". It now settles the evaluation as `error` at
  once, with the provider's reason in the worker log. The Anthropic and Vertex
  extractor also drops `uniqueItems`, another keyword structured outputs
  rejects. A proposal that ended `stale` this way can be checked again from its
  page on `/admin/improvement`.
