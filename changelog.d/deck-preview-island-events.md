### Internal
- **The chat deck preview island talks to the page only through DOM events.**
  It asks for the file-preview modal with an `agnes:file-preview-open` event
  instead of calling `window.openFilePreview`, and the page, not the island,
  opens and closes the chat grid's preview track. This is the ADR-FE-7 island
  contract, so the island can move into the React chat unchanged. No visible
  change.
