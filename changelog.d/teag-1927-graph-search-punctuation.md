### Fixed
- **Graph search now finds a name typed exactly as a document writes it, even with
  brackets, a full stop or a comma.** Searching "Aluminium Alloy (210D)" or
  "Cedarhurst Zippers, Ltd." used to return nothing because the query kept
  characters that stored names turn into hyphens. Search, the CLI and the chat
  agent's graph tool all match it now.
