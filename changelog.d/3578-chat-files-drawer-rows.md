### Changed
- **File names in a conversation's Files panel are readable, and every action
  has a label.** A name wraps onto two lines instead of being cut after about
  18 characters, and the line under it shows size and a short time ("Today,
  12:00 PM") instead of repeating the name as `outputs/<name>`; the folder is
  shown only for a file outside `outputs/`. Download stays on the row; Preview,
  Save to Library and, for HTML and Markdown, Publish as artifact moved into a
  "⋮" menu that opens with the file's full name. The icon-only buttons could
  not be told apart on a touch screen, which has no tooltips.

### Fixed
- **A tooltip no longer sticks on screen after a tap.** Tooltips on icon
  buttons still appear when you hover or move to a button with the keyboard,
  but no longer when a tap or a closing menu puts focus back on the button,
  which left a "More actions" bubble over the next row on phones.
- **Escape closes only the top layer in a conversation.** Pressing Escape in a
  "⋮" menu, a file preview or an upload dialog opened over the Files panel
  closes that layer and leaves the panel open.
