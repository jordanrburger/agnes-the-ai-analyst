### Fixed
- **The CLI reads the files you hand it as UTF-8 on Windows too.** `--rows-file` and `--schema-file` on
  `agnes app tables`, `agnes admin connection add --config-file` / `--token-file`,
  `agnes admin connection secret --from-file`, `agnes admin config apply`, `agnes admin semantic import`,
  `agnes admin semantic source add --kind upload`, `agnes semantic-model validate` / `apply` and
  `agnes agent trigger create --prompt-file` read their file in the Windows codepage (cp1252, cp1250, ...),
  so UTF-8 text with Polish, Czech or other non-English letters failed with `UnicodeDecodeError` or arrived
  garbled. They now read UTF-8. They and every other command that reads a file you name (SQL, JSON,
  Markdown, HTML, prompt and instruction files) accept a UTF-8 byte-order mark (Notepad, PowerShell 5
  `-Encoding UTF8`) and the UTF-16 that PowerShell 5's `Out-File` and `>` write, and refuse any other
  file with one line naming it. Input piped on stdin is UTF-8 on Windows as well, and the files
  `agnes admin config export --out`, `agnes semantic-model export --output` and
  `agnes admin conversations export --out` write are UTF-8. A bug fix, so no rollout switch.
