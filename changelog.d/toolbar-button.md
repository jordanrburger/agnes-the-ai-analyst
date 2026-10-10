### Changed
- Filter buttons across the app now use one quiet toolbar button component.
  The React pages share a new `ToolbarButton`, and the server-rendered pages'
  `.fbar-filter__btn` is restyled to match: borderless, with a primary-tinted
  hover, the primary colour while a filter is applied, and a count pill.
