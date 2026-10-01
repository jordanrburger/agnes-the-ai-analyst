### Fixed
- **Revoking a user's chat access now also closes co-sessions to them.** A
  user whose chat grant was removed could still invite people into their old
  sessions, get a ticket to join a co-session, leave one (restarting its
  agent), fork one into a private copy of the whole transcript, and open
  citation panels. These co-presence and citation endpoints now check the
  chat grant on every request, like the rest of the chat API, so the next
  request after a revocation is refused with 403.
