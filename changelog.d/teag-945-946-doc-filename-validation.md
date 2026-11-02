### Fixed
- Uploading an artifact or a store docs file whose name contains a control character such as a NUL byte now answers 400 `invalid_filename` instead of 500.
- A store docs file named like `evil.md?.html` is now checked by its real final extension and answers 415 instead of being accepted as Markdown.
