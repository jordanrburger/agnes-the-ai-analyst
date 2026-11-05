### Added
- **A definition opens inside Knowledge.** With the `knowledge` switch on, clicking a row on
  Definitions opens the metric, glossary term or ready answer in the side panel (the
  selection is in the URL as `sel`), and every one has a full page at
  `/knowledge/definitions/<kind>/<id>`. The panel and the page show the same content: who
  approved it and when (or "Not reviewed yet"), what it means, other names for it, how it is
  calculated with the SQL one click away, the ready answers on a metric with "Run in chat",
  the semantic model it comes from, related terms, and the data packages that use it. Rows
  get an actions menu (Open, Open full page, Ask Agnes about it). Data package pages list
  "Definitions used here" and link each to its panel.
- **Definitions has a "Needs my action" filter** for people who own a definition (and
  admins): the ones they own that are not reviewed or out of date.
- **Group definitions by semantic model.**

### Changed
- **Definitions use three status words**: Agreed, Not reviewed and Out of date. The panel
  keeps the precise wording.
- **A glossary term that names a metric is shown inside that metric** instead of as a second
  row.
- **Owners appear by name** on metrics and ready answers (`owner.name` on the metric
  approval and certified query responses).
