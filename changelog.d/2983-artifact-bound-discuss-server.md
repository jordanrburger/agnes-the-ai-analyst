### Added
- **A Discuss conversation can now be bound to an artifact's chat settings
  (server side; no page opts in yet).** `POST /api/chat/sessions` with
  `profile: "artifact-discuss"` and `profile_context: {"artifact_id": <ref>,
  "ask": true}` creates a conversation that adopts the artifact's pinned
  agent as instructions only, keeps the Discuss tools, and closes with a
  typed refusal when chat is turned off or the pin changes, gated at every
  turn, spawn, resume and approval like the Ask Agnes companion. Listing rows
  gain `artifact_chat: {bound}`, and `GET
  /api/chat/sessions?profile=artifact-discuss&subject=<id or share id>` finds
  the newest bound conversation. A selection sent in one names its target
  artifact and version, checked as the sender. Postgres-only. See
  `docs/artifacts.md` → *Artifact-bound Discuss conversations*.

### Changed
- **Conversations about an artifact always ask before a write.** In an Ask
  Agnes or Discuss conversation, the web chat no longer offers "Allow for
  session", and the server treats that decision as approving just the one
  call. A reader's standing unattended approvals no longer answer a card
  there, and approval cards are shown even when `chat.approvals_enabled` is
  off.
- **An Ask Agnes frame can show any artifact the reader can read.** Minting
  an `ask` embed code and redeeming it now need only the instance switch
  `artifacts.chat.enabled`, not the artifact's own chat opt-in. Codes are
  still single-use, expire after 120 seconds, cover one version, and re-check
  the reader's access when spent.
