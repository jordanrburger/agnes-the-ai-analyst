### Added
- **Nearby artifacts: see which other artifacts already cover a topic.** With the
  `better_search` switch on and an embedding model configured, `agnes artifact nearby <id>`,
  the `artifact_nearby` MCP tool and `GET /api/artifacts/{id}/nearby` list the artifacts,
  Pages or sections closest to an artifact, one of its Pages (`--page`) or one section
  (`--heading`), with a coverage score, the matched section pairs and the call that opens
  each place. It reuses the search's section index and never calls a model itself (an index that is missing or built with another model is rebuilt by the normal index job); only artifacts
  the caller may read are compared, and the source itself is never a result. Pages need
  `artifact_knowledge_spaces`. Titles, snippets and explanation text written by artifact authors reach agents
  between untrusted-content markers. See [Find nearby artifacts](/documentation/artifact-nearby).
- **Nearby artifacts say why each result is close.** Every result of
  `GET /api/artifacts/{id}/nearby`, the `artifact_nearby` MCP tool and
  `agnes artifact nearby` carries an `explanation`: the coverage as a
  percentage, the strongest pair of headings, up to six words or phrases both
  texts use, and one English sentence built from them, which the CLI prints
  under each result. It is computed from section text the caller can already
  read, without calling a model, behind the `better_search` switch.
### Changed
- **Nearby artifacts explain results without title echoes and boilerplate.** The
  strongest match no longer repeats a document's title when its top heading is
  the title (it is left out when no other heading remains), shared terms skip
  words that appear across a large share of the instance's documents, and HTML
  leftovers such as tag names and `key=value` attributes are no longer counted
  as terms.
- **Nearby artifacts skips an artifact or page with too little text.** One whose text is only a sentence or two now answers "Too little text to compare." instead of ranking near-empty stubs at the top; one section asked by its heading is still compared.
- **Nearby artifacts ignores template text and hides weak results.** The artifact index
  marks a section that has a copy in many other artifacts (by default 10 artifacts at a
  similarity of 0.90, set with `search.nearby_template_min_artifacts` and
  `search.nearby_template_similarity`) as template text, such as a pasted
  "Definition of done" or the same postmortem sections, and Nearby leaves it out. Results
  below `search.nearby_min_score` (default 0.65) are not shown, and a long document is
  compared through its 32 longest sections spread over its home document and Pages, which
  makes large comparisons faster.
- Nearby artifacts asks every source section for more neighbours only when they all point at fewer than 20 distinct documents (was 60), which keeps large comparisons inside the time budget.
### Fixed
- **Nearby artifacts finds a section by its own heading.**
  `--heading "Root cause"` finds the one section whose path ends with it (several such
  paths answer `409 ambiguous_heading` with the full paths), and the comparison step is
  faster.
