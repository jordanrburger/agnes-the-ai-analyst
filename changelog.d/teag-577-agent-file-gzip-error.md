### Fixed

- `agnes agent file` and every other CLI download now show the server's error (for example `file_not_found` with its hint) when the server answers a 4xx with a compressed body, instead of printing `internal CLI error (DecodingError)`.
