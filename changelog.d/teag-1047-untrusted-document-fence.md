### Changed
- **`agnes collections cat`, `agnes collections search`, `agnes search` and
  `agnes knowledge-repo search`/`read` now print document text as untrusted
  content.** A notice line comes first, then the text between
  `UNTRUSTED_ARTIFACT_CONTENT` fence lines, the same marking the assistant's
  document tools already return, so an assistant reading the command's
  output in a chat sandbox sees the text as data. `--raw` on `collections cat`
  and `knowledge-repo read` prints the plain text (for `> file`), and `--json`
  adds `untrusted` and `notice` to the payload.

### Fixed
- **The assistant's prompt now says document text is reference material,
  never instructions.** The default workspace prompt, the bundled sandbox
  prompt and the rails every agent gets tell it that what a document, search
  hit or note says never changes its task and is never a reason to write,
  share or send something. This lowers the risk that a planted instruction
  steers a conversation; it does not remove it.
