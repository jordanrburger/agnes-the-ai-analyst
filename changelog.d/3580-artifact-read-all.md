### Added

- `agnes artifact read --all` reads a whole artifact in one command. It fetches every page from `--offset` to the end, checks that each page continues the same version of the same text and that the joined text matches the length and checksum the server reported, and only then prints it, fenced as untrusted content by default, byte-exact with `--raw`, or as one JSON body with `--json`. A text longer than `--max-chars` (default 5,000,000 characters) is refused before the second page is fetched.
