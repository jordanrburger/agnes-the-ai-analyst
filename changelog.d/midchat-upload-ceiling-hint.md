### Fixed
- **A file attached mid-conversation on an engine-backed instance that is
  larger than the per-turn ceiling (640 KB) now warns before you send it,**
  instead of the upload reporting success while only the agent — never the
  user — learned the file could not reach the running sandbox. The upload
  response carries a `delivery_warning` telling you to start a new
  conversation to use the file; the composer shows it next to the
  attachment chip (or as a warning when the send beat the upload), the
  upload dialogs show it as a warning toast, and `agnes chat upload`
  prints it as a `Warning:` line.
