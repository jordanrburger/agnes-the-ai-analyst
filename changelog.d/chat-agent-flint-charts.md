### Changed
- **The chat agent now draws charts as Flint charts instead of inline SVG.** A chart in a chat answer
  is a themed chart that follows light and dark, with zoom and download, and the agent no longer
  needs `matplotlib` to produce one. Answers that already contain an SVG chart keep rendering.
