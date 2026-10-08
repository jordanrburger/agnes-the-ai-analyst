### Fixed
- **`agnes agent` help now says which commands need a web sign-in.** The
  commands whose server route refuses every personal access token (`create`,
  `delete`, `token`, `scope set`, `webhooks list|add|delete`, memory, credential
  and approvals changes, `profile set`, schedule changes and trigger changes)
  say so in `--help`, instead of only after the server answers 403. Commands
  that also accept your own token (`update`, `sign-ins`, the reads, wallet
  mandates) are unchanged.
- **`agnes admin wallet allowance --help` names the web page,
  `/wallet/allowances`.**
- **`agnes admin mcp tool register` accepts `--input-schema`** (a JSON object,
  or `@path` to a JSON file) and sends it with the tool, as the API already
  allowed; without it a passthrough tool is exposed with no arguments. A
  malformed schema is refused before anything is sent. `agnes admin mcp source
  add` now refuses a name the server would refuse (letters, digits and
  underscores, not starting with a digit, at most 64 characters) before
  sending it, and its help example is a valid name.
