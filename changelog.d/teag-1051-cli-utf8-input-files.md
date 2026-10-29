### Fixed
- **The CLI reads the files you hand it as UTF-8 on Windows too.** `agnes app tables append --rows-file`,
  `agnes app tables declare --schema-file`, `agnes admin connection add --config-file` / `--token-file`,
  `agnes admin connection secret --from-file`, `agnes admin config apply`, `agnes admin semantic import`,
  `agnes admin semantic source add --kind upload`, `agnes semantic-model validate` / `apply` and
  `agnes agent trigger create --prompt-file` read their file in the Windows codepage (cp1252, cp1250, ...),
  so UTF-8 text with Polish, Czech or other non-English letters failed with `UnicodeDecodeError` or arrived
  garbled. They now read UTF-8 and accept the byte-order mark Notepad and PowerShell 5 write. Input piped on
  stdin is UTF-8 on Windows as well, and the files `agnes admin config export --out`,
  `agnes semantic-model export --output` and `agnes admin conversations export --out` write are UTF-8. A
  file or pipe that is not UTF-8 is refused with one line naming it, not an internal error. A bug fix, so
  no rollout switch.
