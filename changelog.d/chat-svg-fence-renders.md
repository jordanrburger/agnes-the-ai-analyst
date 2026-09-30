### Fixed
- **A chart the agent draws by hand now shows up as a chart in the web chat, not
  as its SVG code.** When the plotting library was missing, the agent wrote the
  SVG itself and wrapped it in a ` ```svg ` code block, so the answer showed the
  markup. In an answer, a ` ```svg ` block now renders as the image it contains.
  So do ` ```xml ` and ` ```html ` blocks whose only content is one `<svg>`,
  such as a matplotlib file with its XML header. The chart is sanitized the same
  way as an unfenced inline `<svg>`. Code blocks with anything else in them,
  including an SVG that is still streaming in, stay code. Plans, tool results
  and quotes still show SVG as code. Conversations already stored show their
  charts on the next load.
