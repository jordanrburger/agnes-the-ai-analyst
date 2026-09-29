### Added
- **Ask Agnes in Artifacts: Pick and Region selections with chart images.**
  The companion page's *Select* control now offers **Pick** (click an
  element or a chart — a Chart.js or ECharts bar names its dataset, label
  and value) and **Region** (drag a box around part of the document)
  beside Text. A pick or region stages a chip — an excerpt with the whole
  text behind *Show all*, the bound query name, "chart image attached" or
  "image unavailable", and a thumbnail of every staged image — and rides
  with the reader's next question; a `<canvas>` chart (Chart.js, ECharts'
  canvas renderer) is captured as a PNG inside the frame, under the reader
  host's existing CSP. A chip is staged or replaced only while the reader is acting, never
  by author code on its own. The server grounds it, never trusting the frame: the text
  is verified against the bound version, every named query is resolved
  from the reader's own displayed snapshot (never a fresh run, never the
  frame's numbers; rows bounded per row and per query), each image is
  validated, decoded under a bomb guard and re-encoded before it reaches
  the model through the ordinary chat upload path — staged only after
  everything that can still refuse the submit — and the whole selection
  lands as one fenced untrusted JSON block. Canvas charts (Chart.js,
  ECharts' canvas renderer) are captured; an inline SVG chart is not — it
  ships its text and binding and the chip says "image unavailable".
  Authors declare which query fed an element with
  `data-agnes-query` / `data-agnes-key` or `Agnes.bind(el, name, key?)`;
  the `artifact-publisher` skill tells authoring agents to bind charts and
  cards and to keep the WebGL drawing buffer. The parent-side mode control,
  validation, chip text and Send payload are one reusable module
  (`js/artifact_selection_panel.js`) ready for the unified chat pane. See
  `docs/artifacts.md` → *Pick and Region*.
