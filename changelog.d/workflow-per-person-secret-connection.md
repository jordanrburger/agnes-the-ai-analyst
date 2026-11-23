### Fixed
- **A workflow can use a per-person connection you connected with your own token.** A workflow
  used to count a per-person connection as connected only after an OAuth sign-in, so a token
  stored under Connections (or with `agnes mcp my-secret set`) left readiness red with "this person
  has not connected their own account", even though the tool call itself accepts that token. A
  workflow now checks the same credential the call would use. An expired OAuth sign-in that can't
  be renewed now counts as not connected, because the call would fail with it.
