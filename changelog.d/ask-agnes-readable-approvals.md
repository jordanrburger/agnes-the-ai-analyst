### Changed
- **Approving an artifact write in chat is now readable.** When the agent wants
  to post a comment, reply to one or publish a new version, the approval card
  leads with one plain sentence — "Agnes wants to **post a comment** on
  *<title>* (version N)" — with the document's title and link resolved by the
  server as the session's user (never trusted from the model's arguments; an
  artifact you cannot open is named as such), then the text it is about to
  post — a comment or a Markdown version rendered, an HTML version shown as
  source — with its title, quoted passage, note and a compact what-changes
  line for a version, and keeps the raw arguments behind a "Technical
  details" disclosure. A version also says what it does to live data (queries
  added, removed or changed by name against the current version — a changed
  SQL, description or row limit each said as such, with the limit's old and
  new value — and each submitted query's SQL, description and row limit
  listed; "review before allowing" when the current
  bundle cannot be checked) and to the design system (a reference replaced,
  added, or cleared by omitting it), and a Markdown update over an HTML-only
  version is sized against its HTML page rather than reported as 0 B. The
  card shows every argument the write carries: the Markdown source kept
  beside an HTML version as its own "Markdown export" block, the version's
  listing summary and keywords, a passage comment's surrounding text, and
  any argument the card has no wording for as "Also sets <name>: <value>" —
  nothing is left to the truncated raw call. A guard test holds the card to
  each tool's full parameter list. The card previews what the tool actually
  sends, not its raw arguments — a Markdown source sent with a Markdown body
  is dropped by the tool and the card says so ("Ignored: …") instead of
  promising it as the export — and it cuts text only at the server's own
  limits, so every comment or reply the server accepts is shown whole; a
  version body is an excerpt and the notice says exactly how many characters
  are not shown. A write the server would refuse is said up front ("This
  comment will be refused: the text around the quote is longer than 512
  characters") — the card runs the server's own validators on what the tool
  sends — and every cut field is named, so nothing cut is presented as
  complete only to fail after the approval; those checks are the artifact
  service's own dry run, shared with the write itself, so a comment over the
  size limit in bytes (not just characters) is refused on the card too, as is
  a live-data query the server would not run or a bundle over the query cap.
  What the card shows is what the server stores — a trimmed summary,
  lower-cased de-duplicated keywords, a comment title with its whitespace
  collapsed — never the raw input. A version published without a live-data
  bundle shows the bundle it carries forward from its base version, a publish
  that asks to be refused when its base is no longer the latest says so and
  is refused on the card when that is already the case (judged by the
  versions that exist, so a deleted newest version does not count). The
  title shown and the "new title" verdict, the sizes and the carried-forward
  bundle's differences are all computed the way the write computes them. A
  Markdown source kept beside an HTML page is shown even when it equals the
  page. The readable card appears when the assistant uses its built-in
  artifact tools; a run of the `agnes artifact` command is approved as the
  command it is. The header copy reads "Nothing is posted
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
  manager drops that key before any client sees the frame. The card appears
  where the three tools can ask: the kai engine's chat runtime; the native
  runner's stdio MCP server does not expose them, so an agent there posts
  through the `agnes artifact` CLI and gets the plain Bash card.
- **A written comment says where it landed.** `POST /api/artifacts/{id}/comments`
  and `.../replies` (and the `artifact_comment` / `artifact_comment_reply`
  tools, `agnes artifact comment`) return `artifact_title` and `url` — the
  review page opened on the new thread (`/p/<share>/review#rv-thread-<id>`,
  which the review page now honours; the current version's page, never an
  older one — the page's composer posts to the current version whatever it
  shows) — so the agent confirms "Your comment is on [<title>](<url>)
  (version 1)" instead of a bare thread id. A review link naming a version an
  Editor has since deleted no longer answers 404: the review page sends the
  reader to the current version's page with the thread still focused.
- **The `artifact-discuss` persona writes for the document's readers**: short
  title, conclusion first, numbers with unit and period, sources in words with
  a link by title, no ids, tool names, query names, "Drafted with Agnes"
  boilerplate or signature (the system records the author); the companion may
  draft a comment in chat and point to the full chat to post it. The
  `artifact-collaboration` skill says the same.
