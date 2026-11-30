### Fixed
- **CLI file downloads work on Windows again.** `agnes store mine`, `agnes admin store pull`, artifact
  and sheet exports, chat and agent file downloads and collection downloads failed on Windows with
  `internal CLI error (AttributeError)`. They now save the file. On macOS and Linux a replaced file
  still keeps its permissions.
