### Fixed
- **A chat on the docker provider can no longer change a file the user
  uploaded in another chat, and an agent's memory no longer shows up in the
  user's other chats.** A session's `uploads/` is now read-only at
  `/work/uploads` as well as over the workspace path: its entries are hard
  links into the user's upload pool, so writing one through the writable
  `/work` changed the same file for every chat that could see it. An agent's
  `.claude/agent-memory.md` is written into a private copy of that session's
  `.claude` instead of through the link into the shared workspace, where it
  stayed behind for every later chat of the user, whichever agent it ran;
  a copy left there earlier is removed when a session is prepared. The
  docker provider's workspace stays shared across one user's chats by
  design — `docs/cloud-chat.md` now says so and points to `kai-agent` where
  chats must not see each other's working files.
- **A scoped agent no longer starts with its owner's full corporate memory
  when narrowing that memory fails at spawn.** The failure used to leave the
  caller-wide rules in the session; the session now gets an empty set
  instead, as the narrowing step already promised. The user's own workspace
  is untouched.
