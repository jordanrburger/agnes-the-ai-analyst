### Fixed
- **CLI file downloads work on Windows again.** `agnes store mine`, `agnes admin store pull`,
  `agnes collections download` and chat and agent file downloads failed on Windows with Python 3.11 or
  3.12 with `internal CLI error (AttributeError)`. They now save the file. On macOS and Linux a replaced
  file still keeps its permissions.
