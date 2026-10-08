### Fixed
- **A file dropped on the comment box of `/me/issues` and `/admin/issues`
  attaches again.** Since the pages moved to React only the "Attach files" box
  took a dropped file: one dropped on the text you were writing was silently
  ignored. A file dropped anywhere on the comment box now attaches (a dropped
  folder is skipped), the box is outlined while a file is dragged over it, and
  dragging text inside the comment box or the admin note fields moves it again
  instead of doing nothing. A pasted screenshot, or an image copied from a
  page, attaches once; a paste that also carries plain text, such as cells
  copied from a spreadsheet, pastes the text and attaches nothing. Dropping a
  file on a closed report no longer opens the file in the browser.
