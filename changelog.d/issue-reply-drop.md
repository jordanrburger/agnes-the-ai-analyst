### Fixed
- **A file dropped on the comment box of `/me/issues` and `/admin/issues`
  attaches again.** Since the pages moved to React only the "Attach files" box
  took a dropped file: one dropped on the text you were writing was silently
  ignored. A file dropped anywhere on the comment box now attaches, the box is
  outlined while a file is dragged over it, and dragging text inside the box
  moves it again instead of doing nothing. A paste that carries a file (a
  screenshot, or an image copied from a page) attaches it once and no longer
  also inserts its text.
