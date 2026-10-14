### Fixed
- **A report or comment with runaway nesting no longer freezes or blanks the issue page.** A body of
  thousands of nested quote markers, list markers or emphasis used to hang the browser or crash the
  whole page in `/me/issues` and `/admin/issues`, every time it was opened. Nesting deeper than 32
  levels now flattens into the 32nd, and a comment with more than 4,096 emphasis, strikethrough or
  link markers in one run of lines without a blank line shows all those markers as plain
  characters. If a comment still cannot be rendered, only that comment is shown as plain text, with
  a short note, and its neighbours keep their formatting.
