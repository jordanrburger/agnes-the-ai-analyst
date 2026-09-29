### Added
- **"Incorporate into a new version" on an artifact's open comments.** On
  `/artifacts/{id}`, an Editor who can start a chat sees the button on every
  open comment of an artifact that still takes versions (not final, not
  trashed). It opens the "Discuss in Agnes" conversation about that artifact
  in the same tab with a pre-filled, never sent, request to fold exactly that
  comment into a new version and mark it addressed there; the agent's version
  submit and status change still go through the usual approval cards. The
  link carries only the comment id — the chat page fetches the comment as the
  signed-in user and builds the sentence from a fixed template that names the
  comment by id only (its title is shown to the reader beside the "Discussing"
  line, never inside the request), so neither a crafted link nor a commenter
  can plant text; a comment the user cannot read leaves the ordinary starter
  question in place, and a request that arrives after the person has switched
  conversations is dropped. (#2983)

- **`require_head` on publishing an artifact version.** `POST
  /api/artifacts/{id}/versions` (`require_head: true`), `agnes artifact
  update --require-head` and MCP `artifact_update(require_head=True)`
  refuse the publish with `409 base_not_head` — the body's `head_version`
  naming the current head — when `base_version` is no longer the latest
  version, checked inside the write transaction so a publish that lands
  meanwhile cannot be overwritten. Off by default. The comment-fold
  conversation publishes with it and re-reads the head on that refusal
  instead of publishing stale content over another Editor's change. (#2983)

### Changed
- **A new artifact version published without `queries` keeps its base
  version's live-data bundle.** `POST /api/artifacts/{id}/versions`,
  `agnes artifact update` and MCP `artifact_update` used to store a version
  with no `queries.json` when the field was omitted, so a text-only edit —
  or an agent folding in a comment while live data was off, when the
  manifest shows no queries to re-send — silently erased the queries.
  Omitted (or `null`) now means "unchanged": the base version's bundle is
  carried forward unchanged (re-serialized canonically); an explicit `[]`
  still removes it. A bundle the
  object store cannot return refuses the publish with `503
  queries_unavailable` (retryable), and one that reads back empty or
  unparseable with `422 invalid_queries` — never a version quietly
  published without its queries. (#2983)
