### Fixed
- **A dialog's dimmed backdrop now covers the whole page.** Opening a dialog
  such as New artifact left the sidebar, its section headings and the frame of
  the main panel bright above the dimmed page, because the backdrop layer had
  no stacking order. The design-system tokens now reach that layer too.
