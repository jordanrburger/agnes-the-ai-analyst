### Fixed
- **The public design-system gallery can reach beyond the newest 200 systems.**
  Follow the Next page link to browse older systems, or pass the JSON response's
  `next_cursor` as `cursor`. Pages keep newest-first order and load at most 200
  previews; invalid cursors return a clear client error. An empty later page
  says there are no more systems and links back to the gallery.
