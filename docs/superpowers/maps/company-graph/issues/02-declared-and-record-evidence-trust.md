# 02 — Does the verbatim gate apply to declared and record evidence, and how do we stop declared claims poisoning the graph?

Type: research
Status: open
Blocked by: 01

## Question

Spec §8's gate checks a quote against document chunks or stored identity strings. An
anchor has no chunks. What does "verbatim" mean for a record, and for an author's
declaration?

Decide:

- What a quote is on each route (a stored field of the record? the artifact's own text?).
- How author-declared claims are labelled, on every surface.
- How to contain a bad author. Today only admins can ingest. Declared claims let any
  approved publisher attach claims to an existing entity, and the latest document date
  wins an attribute (spec §4), so one artifact could overwrite a value other people read.
- Prompt injection through a published artifact, where the content is author-controlled
  and later reaches an agent as a quote.
- Artifacts with viewer-mode live data, where each reader sees different content. Only
  static content can be evidence.
- Copies: an artifact built from a restricted document (#4063, ninth case).
