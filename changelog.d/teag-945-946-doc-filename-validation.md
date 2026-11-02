### Fixed
- Uploading an artifact or a store docs file whose name contains a control character such as a NUL byte now answers 400 `invalid_filename` instead of 500.
- A store docs file is now checked by its real final extension, so `evil.md?.html` answers 415, and a name containing `?` or `#` answers 400 `invalid_filename` because its download link could not resolve.
