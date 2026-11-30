### Fixed
- **Typing into New workflow no longer freezes a long Workflows list.** With about 300 workflows every keystroke took over 100 ms (750 characters froze the page for over 30 seconds). It now takes about 20 ms on cards and 10 ms on the list.
  - The list shows its first 48 workflows and adds more as you scroll, and the browser skips the style work for cards that are off screen.
  - While the dialog is open, the page's own shortcuts (`f` for Filter, `/` for search, Space for Quick look, Escape for the panel) do nothing. Keys typed while focus has slipped out of the dialog go into its text box instead of the page.
