### Added
- **Attach an artifact to the conversation you are in.** The chat composer's
  "+" menu gains *Artifact — attach a document you can read*: a searchable
  picker over the artifacts you can read (the same list as `/artifacts`)
  whose search box also takes a pasted artifact link. A pick is staged as a
  chip above the composer (up to five per message) and goes with your next
  message on any web chat — plain, "Discuss in Agnes" or the companion — as
  a server-composed note that names each artifact by identifier and head
  version and tells the agent to read it with `artifact_read` /
  `artifact_query` (or `agnes artifact read <id> --version N` on the docker
  runtime), the titles fenced as untrusted author content. Every reference
  is resolved as you under the "Discuss in Agnes" rule; a link you cannot
  read refuses the message, naming nothing, and the page keeps it as a
  *Not sent* message with **Restore** and **Discard** — nothing moves into
  the composer until you press Restore, and Restore is all or nothing (it
  never drops a chip on either side to fit under the five-per-message
  cap), so a message you are already typing is never mixed with it and a
  later send cannot lose it. The transcript shows such a message as chips plus your question, and the
  conversation's title comes from the question. Audit action
  `chat.artifact_attached` (ids and a count only). See `docs/artifacts.md` →
  *Attaching an artifact to the conversation you are in*.

### Fixed
- **The Preview pane and the artifact companion name the limit that
  actually refused a message.** Every budget-like refusal used to read as
  "this agent has used its budget for the month" — including the sender's
  daily spend cap (`chat.daily_anthropic_spend_usd`), which resets at
  midnight UTC. The daily cap, the per-conversation token budget, the hourly
  message rate, the agent's monthly budget and an upstream provider rate
  limit now each get their own sentence, matched on the server's frame kind
  first.
- **A companion message the server refuses before persisting it (a sending
  limit, a refused attachment) comes back to the composer** — also after a
  page reload that re-adopted the conversation, where the composer was
  cleared with nothing to show for it. The bubble that stood for the
  undelivered message is removed, the question and its staged quote are
  restored, and the error box says which limit refused it. The companion and
  builder previews now send a per-message `client_msg_id`, so the server's
  refusal names the message it answers.
- **"Open in full chat" no longer fails on the conversation you are
  leaving.** With several conversations open, the copy into a full chat hit
  the per-user concurrency cap although the companion being left held one
  of the slots. The companion's runner is released first (the conversation
  stays resumable) and the copy is retried; a cap held by other
  conversations still answers `429 concurrency_cap`, now shown as "You have
  too many conversations running at once. Close one (or wait a minute) and
  try again." on the companion page and the builder previews — never the
  raw kind in parentheses.

### Changed
- **"New conversation" on the artifact companion page.** The page restores
  your latest conversation for the version you are viewing; the new toolbar
  button (beside "Open in full chat") starts a fresh one without waiting for
  the server to refuse the old one, which stays as it is. A reload restores
  the conversation that has messages — an empty fresh session never hides
  the previous one.
- **The artifact companion selects text by default.** The *Select* toggle
  on the "Ask Agnes" page starts at *Text*, so highlighting a passage in
  the document stages it as a chip for the next question at once; *Off*
  remains available. A staged passage is still visible and removable
  before Send, still verified against the artifact by the server, and the
  page still ignores whatever the frame posts while *Off* is selected — and,
  while *Text* is on, stages or replaces a chip only on a real gesture
  (browser user activation), so the document's own script cannot swap what
  you are about to send.
