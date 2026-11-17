### Fixed
- **Only a person answers an approval card.** A chat sandbox or agent
  credential, even one bound to the same conversation, can no longer answer
  that conversation's cards (REST `403 person_required`, and the same on the
  web chat's WebSocket); the card waits for the person.
- **Removing an allowed action from an agent's action policy always asks**
  the owner, so emptying the list can no longer lift every limit at once.
- **Removing the password from a public link always asks**, like making
  something public (behind `approval_levels`).
- **In a shared chat, only your own follow-ups join your answer** (behind
  `chat_merge_follow_ups`); someone else's message waits for its own turn and
  runs as them.
- **A full-surface personal token can only lower an approval level and confirm
  or undo changes that are not critical** (behind `agent_surface_parity`);
  raising a level or a critical change needs the person in the web UI.
