### Changed
- **Approving an artifact write in chat is now readable.** When the agent wants
  to post a comment, reply to one or publish a new version, the approval card
  leads with one plain sentence — "Agnes wants to **post a comment** on
  *<title>* (version N)" — with the document's title and link resolved by the
  server as the session's user (never trusted from the model's arguments; an
  artifact you cannot open is named as such), then the comment or version
  text rendered as the readers would see it (title, quoted passage, note, a
  compact what-changes line for a version), and keeps the raw arguments behind
  a "Technical details" disclosure. The header copy reads "Nothing is posted
  until you allow it."; other tools keep their card unchanged, and so do the
  buttons and "Allow for session". The artifact companion draws the same card.
  Only these three writes are previewed — a share, password, trash or purge
  call keeps its reason and visible arguments. The title and link are
  resolved for the session's effective identity (a co-session's or scoped
  agent's intersection, never the owner's whole authority) under the write
  route's own read predicate; an artifact the session cannot open contributes
  nothing from the registry. The `approval_request` frame carries the new
  `preview` object (web card and reconnect replay; the AG-UI stream forwards
  its fixed field set and the plain reason only); both providers put the
  call's `arguments` on the frame for the server to derive it from, and the
  manager drops that key before any client sees the frame.
- **A written comment says where it landed.** `POST /api/artifacts/{id}/comments`
  and `.../replies` (and the `artifact_comment` / `artifact_comment_reply`
  tools, `agnes artifact comment`) return `artifact_title` and `url` — the
  review page opened on the new thread (`/p/<share>/review?v=N#rv-thread-<id>`,
  which the review page now honours) — so the agent confirms "Your comment is
  on [<title>](<url>) (version 1)" instead of a bare thread id.
- **The `artifact-discuss` persona writes for the document's readers**: short
  title, conclusion first, numbers with unit and period, sources in words with
  a link by title, no ids, tool names, query names, "Drafted with Agnes"
  boilerplate or signature (the system records the author); the companion may
  draft a comment in chat and point to the full chat to post it. The
  `artifact-collaboration` skill says the same.
