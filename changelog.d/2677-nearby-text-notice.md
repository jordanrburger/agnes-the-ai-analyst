### Fixed
- **`agnes artifact nearby` no longer promises content markers it does not print.** The text output told the reader that
  author text sits between `UNTRUSTED_ARTIFACT_CONTENT` markers, but only `--json` fences it. The text output now carries
  a notice that names no markers.
