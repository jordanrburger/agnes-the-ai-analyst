### Changed
- **BREAKING Artifacts: sharing roles are Reader, Commenter and Editor.** The
  levels an owner gives a group are now named like Google Docs: *Reader*
  (reads), *Commenter* (reads and comments), *Editor* (publishes new
  versions, changes settings, moderates comments); the owner and admins are
  Editors. The stored values (`read` / `contribute` / `manage`) are unchanged,
  and the role names are accepted as aliases wherever a level is given —
  `PUT /api/sharing/publication/{id}` `levels`, `agnes artifact share --level
  commenter`, MCP `artifact_share(level="editor")`.
- **BREAKING Artifacts: one way to contribute — comments.** Feedback and
  proposed versions are merged into comments, of two kinds on one object: a
  *passage comment* anchored to a quote (the review page, unchanged) and a
  *document comment* — Markdown up to 200 KB about the whole version, what an
  assistant sends, often the complete suggested text. Every comment has a
  status — open, addressed (in vN) or dismissed — that an Editor sets; its
  author may withdraw it. REST: `POST /api/artifacts/{id}/comments` (with or
  without `selector`), `GET …/comments?status=&kind=`, `GET` and `PATCH
  …/comments/{thread_id}`; reader host `POST /p/{share_id}/comments` and
  `…/comments/{thread_id}/status`. CLI `agnes artifact comment <id|link>
  --file notes.md`, `agnes artifact comments <id|link> --status open`, `agnes
  artifact comment-status <id|link> <thread> --addressed-in N | --dismiss |
  --reopen`. MCP `artifact_comment` (document; `quote=` for a passage),
  `artifact_comments`, `artifact_comment_get`, `artifact_comment_status`.
- **Artifacts: who may comment and who sees comments are two switches.**
  *Anyone who can open it may comment* (on by default; off → only Commenters
  and Editors) and *Comments are visible to everyone who can open it* (on by
  default; off → each person sees only their own, Editors see all) replace
  the old comments setting (`comments_open` / `comments_visible` on `PATCH
  /api/artifacts/{id}`, `agnes artifact settings --comments-limited
  --comments-private`, MCP `artifact_settings`). A reader's watch hears about
  a comment only when they may see it.
- **Artifacts detail page.** *People & access* shows the three roles with a
  one-line explanation each, a two-line *How others can contribute*, the two
  comment switches and the reader menu; the *Feedback* panel is now a
  *Comments* panel listing both kinds with Open / Addressed / Dismissed
  filters, *Mark addressed in vN* / *Dismiss* / *Reopen*, and a *Write a
  document comment* box. *Settings* is now *Lifecycle* (Draft / Final only,
  with a short explanation and a *coming soon* note about adding a Final
  artifact to the Library). The review page lists document comments beside
  passage comments, with their status.
- **Artifacts: webhook and watch events are `version`, `comment` and (owner
  webhooks only) `read`.** Stored event lists are migrated; `proposal` and
  `feedback` become `comment`.
- Alembic `0130_artifact_comments_unified` migrates existing data: resolved
  threads become addressed (in the newest later version) or dismissed;
  feedback rows become document comments (same id, status and body) and
  `artifact_feedback` is dropped; each proposed version becomes a document
  comment by its proposer (the proposed Markdown when the object store is
  reachable at migration time, else a note) and the version is deleted;
  `comments_mode` `anyone` → comments open, `shared`/`off` → limited to
  Commenters and Editors.

### Removed
- **BREAKING Artifacts: proposed versions.** Only Editors publish versions;
  anyone else is pointed at a document comment. Removed:
  `accept_versions_mode`, `POST …/versions/{n}/promote`, the reader host's
  `POST /p/{share_id}/versions`, `agnes artifact propose|promote|reject`
  (use `agnes artifact delete-version`), MCP `artifact_propose` /
  `artifact_promote`, the `publications.limits.max_proposed_versions` limit.
- **BREAKING Artifacts: feedback as a separate object** —
  `/api/artifacts/{id}/feedback*`, `/p/{share_id}/feedback`, `agnes artifact
  feedback …`, MCP `artifact_feedback_*` (use comments).
- **BREAKING Artifacts: guest invitations.** External sharing is a public link
  with an optional password; there is no guest credential. Removed:
  `/api/artifacts/{id}/invitations*`, `X-Publication-Guest`,
  `/p/{share_id}/guest` and `/guest/session`, the `#invite=` link, `agnes
  artifact invite|invitations|invitation-update|revoke-invite`, MCP
  `artifact_invitation_*`, the *Guest invitations* panel,
  `publications.invitation_ttl_days` and
  `publications.limits.max_invitations_per_publication`.
  `external_access: deny` now governs public links only. Guest-written
  comments stay (labelled "former guest").
