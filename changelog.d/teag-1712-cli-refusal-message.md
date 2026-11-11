### Fixed
- **CLI failures print the server's sentence instead of a raw JSON object.** When
  the server refuses a request with a `message`, every `Failed: ...` line now
  shows that sentence, its error code in parentheses and its `hint` on a second
  line, instead of the whole structure.
