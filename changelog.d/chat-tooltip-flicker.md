### Fixed
- **Tooltips on the chat page no longer flicker.** Hovering an icon button on `/chat`, such as
  the "More actions" button of a conversation in the sidebar, showed its tooltip, hid it and
  showed it again. The chat page drew a second tooltip of its own on top of the shared one; it
  now uses only the shared tooltip, like every other page.
