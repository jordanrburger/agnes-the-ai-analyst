### Changed
- **A general question gets a direct answer, and "a picture" gets a picture.**
  The chat agent's workspace prompt — and the rails every persona-backed agent
  carries — now names the case where a question is about the world in general
  (it names no table, metric, document, client, project or figure of the
  organization) and tells the agent to answer from what it knows instead of
  opening with a document and knowledge search, to put the "we may have our
  own definition of this" sentence last rather than first, and to draw a
  requested picture, visual or illustration as an inline `<svg>` rather than a
  mermaid flowchart of boxes. Such an answer still ends with a `sources`
  block: one `assumption:` line saying nothing of the organization's data was
  consulted, or a `glossary:` citation when the one allowed glossary lookup
  found a governed term the answer relies on.
  Observed on a live instance: "make me a picture of the consumption models of
  a custom proposal-generation AI solution" cost two searches (one 7.6 s,
  returning chunks of an unrelated deck), a preface about what the semantic
  layer does not define, and two flowcharts — while a plain assistant with no
  tools answered with a designed illustration and no preface. A question that
  names something of the organization is unchanged: find the folder, read the
  file, cite it.
