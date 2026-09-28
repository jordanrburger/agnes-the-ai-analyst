### Fixed
- **A Discuss conversation whose reader has lost access to the artifact now
  falls back to the ordinary chat**, on both chat providers, instead of
  keeping the previous persona and skill around. "Discuss in Agnes" uses the
  same access check as the chat itself, including the Google-group resync
  retry.
- **Discuss in Agnes now opens in the same tab**, because a new tab opened
  from an artifact inherits its sandbox and cannot load Agnes.
- A Discuss session profiled before its stale-persona cleanup existed also
  falls back correctly now: its session directory carries a real `CLAUDE.md`
  with no ownership marker, and that is now recognized and re-linked to the
  default when access is revoked. Its `.claude` tree is
  deliberately left as it is: in a session without the marker it may hold an
  agent's narrowed rules or a preview skill, and the profile skill it may
  still carry contains no artifact identifier.
