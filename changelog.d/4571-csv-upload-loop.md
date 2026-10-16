### Fixed
- **CSV / files in Add data now offers Upload a file.** It opens the Library's upload dialog, so an admin
  who starts from Connect a source reaches the upload instead of a pane with only a link. The Library's
  + Add menu, the upload dialog, first-time setup and `agnes library upload --help` now say that a CSV or
  Excel file becomes a table you can share, and no longer call an admin's upload private where
  `library.auto_share_admin_uploads` shares it with Everyone.
