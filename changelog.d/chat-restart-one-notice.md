### Fixed
- **A restart during a chat shows one notice instead of four.** The conversation keeps
  reconnecting for as long as Agnes is away instead of giving up after two minutes of a
  longer deploy; when Agnes comes back as a new version, the restart notice itself says so
  and offers Reload instead of a separate update toast; if the conversation still cannot
  reconnect, its failure replaces the restart notice and offers Reload; and an action that
  fails because the server is away says once that Agnes isn't answering instead of showing a
  red "Something went wrong" toast.
