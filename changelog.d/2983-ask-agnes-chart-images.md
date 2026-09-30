### Added
- **Ask Agnes: chart pictures with Pick and Region.** Picking a chart drawn
  on a canvas (Chart.js, ECharts' canvas renderer) in an artifact docked
  beside the conversation, or dragging a box over up to three of them, now
  sends a picture of each chart with the question, so the model sees the
  chart as well as its numbers. The staged chip shows a thumbnail of every
  picture before Send. An SVG chart sends its text and bound data only and
  its chip says the image is unavailable; a blank or cross-origin canvas is
  reported the same way. The server validates each picture, decodes it
  under a pixel bound, re-encodes it with every metadata chunk stripped,
  fits it into the per-turn upload budget, and hands it to the sandbox
  through the ordinary chat upload path only after everything that can
  still refuse the question has run; a question that is never saved leaves
  no file behind. `artifacts.chat.selection_images` (0-3, default 3, in
  `/admin/server-config`) sets how many pictures one selection may send; 0
  turns them off. See `docs/artifacts.md` → *Pick and Region*.
