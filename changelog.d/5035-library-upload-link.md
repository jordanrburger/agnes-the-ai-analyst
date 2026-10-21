### Fixed
- **Upload a file in the CSV / files pane of Add data opens the Library's Upload files window
  again.** Since the Library moved to React it ignored `?upload=1` and showed the overview
  instead; it now opens the window once the page has loaded and drops the parameter from the
  address.
