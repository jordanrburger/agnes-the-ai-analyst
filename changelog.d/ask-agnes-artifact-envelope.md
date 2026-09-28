### Changed
- `agnes artifact read` now prints its page as untrusted content by default:
  a notice line, then the text between two
  `<<<UNTRUSTED_ARTIFACT_CONTENT <nonce>>>>` fence lines sharing a per-call
  random nonce (the content itself unchanged between them) — the docker chat
  runtime reads this stdout, so what the model sees is labelled as the
  author's data, never instructions. `--raw` restores the byte-exact output
  for `agnes artifact read … > file`; `--json` prints the raw body plus
  `untrusted`, `notice` and `next_offset`. The MCP tools carry the same
  envelope: `artifact_read` returns the fenced page with `untrusted: true`
  and a `notice`, and `artifact_query` keeps its rows structured but marks
  the whole result — description, column names, every cell — untrusted.
  `agnes artifact query` prints that notice on stderr and leaves stdout
  unchanged.

### Added
- `GET /api/artifacts/{id}/content`, MCP `artifact_read` and
  `agnes artifact read --json` return `next_offset` — where the next page
  starts on the original text, `null` on the last page — so a caller pages
  by it rather than by the length of a page the fence made longer; `sha256`
  and `total_chars` keep describing the original text.
