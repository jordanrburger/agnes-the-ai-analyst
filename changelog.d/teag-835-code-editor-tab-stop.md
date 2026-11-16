### Fixed
- **Code editors no longer fail the axe `scrollable-region-focusable` check.**
  The prompt, template and policy editors (`/admin/prompts` and every other
  form code field) now mark their editable area as a keyboard tab stop, so
  automated accessibility runs stop reporting the editor's scroll area as
  unreachable. The Tab order and keyboard scrolling are unchanged.
