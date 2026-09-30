### Added
- **Ask Agnes in Artifacts: Pick and Region selections.** The companion
  page's *Select* control now offers **Pick** (click an element or a
  chart — a Chart.js or ECharts bar names its series, label and value)
  and **Region** (drag a box around part of the document) beside Text. A
  pick or region stages a chip — an excerpt with the whole text behind
  *Show all*, the chart hit and the bound query names — and rides with the
  reader's next question. A chip is staged or replaced only while the
  reader is acting, never by author code on its own. The server grounds
  it, never trusting the frame: the text is verified against the bound
  version, every declared query is resolved from the reader's own
  displayed snapshot (never a fresh run, never the frame's numbers; rows
  bounded per row and per query), and the whole selection lands as one
  fenced untrusted JSON block. Authors declare which query fed an element
  with `data-agnes-query` / `data-agnes-key` or `Agnes.bind(el, name,
  key?)`; the `artifact-publisher` skill tells authoring agents to bind
  charts and cards. The parent-side mode control, validation, chip text
  and Send payload are one reusable module
  (`js/artifact_selection_panel.js`) ready for the unified chat pane.
  Chart pictures are not part of this change. See `docs/artifacts.md` →
  *Pick and Region*.
