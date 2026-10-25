### Fixed
- **CLI tables keep a space between an id and the next column.** `agnes artifact list`,
  `agnes artifact versions`, `agnes artifact connections`, `agnes design-system list`,
  `agnes content-system list`, `agnes issue list`, `agnes admin issue list`,
  `agnes admin artifacts usage`, `agnes agent tools` and `agnes admin mcp effective-tools`
  printed a value that filled its column straight into the next one, so a 24-character
  artifact id read as `…EI2draft` and could not be copied. The id, slug, author and owner
  columns are now as wide as their values and always followed by a space, and
  `agnes design-system list` shows `-` instead of `None` for a design system with no
  version yet.
