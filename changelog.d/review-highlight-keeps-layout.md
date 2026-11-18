### Fixed
- **Commenting on a passage that crosses a table cell or list item no longer
  breaks the page.** A highlight that spanned two cells, rows or bullets moved
  copies of the table row or list item inside the highlight, so rows rendered
  inside other cells and bullets multiplied each time comments refreshed. Each
  piece of the passage is now highlighted where it stands, and the document
  structure is left untouched.
