### Fixed
- **Corporate memory now reaches the chat sandbox — "required" means the same
  thing on the web chat as on a laptop.** The delivery channel for an approved,
  required, granted knowledge item is `.claude/rules/km_*.md`, which Claude Code
  loads at session start, and the only thing that ever wrote those files was
  `agnes pull` — a command the sandbox is explicitly told never to run. So
  `GET /api/stack` reported a memory domain `materialized: true` for a session
  whose filesystem held none of its items, and the agent found them only if it
  chose to call `knowledge_search`. An admin curating the library for the people
  on the web chat was curating for nobody. Both chat providers now materialize
  the caller's own bundle: the native/docker sandbox at workspace convergence
  (so an item marked required today lands in the next session, not after the
  next Agnes upgrade), and the embedded `kai-agent` engine as members of the
  workspace tarball it mounts instead of a directory. Selection is the body of
  `GET /api/memory/bundle` itself (`build_agent_bundle`), so audience groups,
  domain grants, the personal opt-out, `distribution_mode` and the token budget
  are applied in one place and a sandbox can never receive an item the caller's
  own `agnes pull` would not. Rendering is one shared module
  (`src/memory_rules.py`) for all three writers, so the provenance header two
  adversarial reviews shaped cannot drift between surfaces — the single honest
  difference is the sentence naming the writer, since a sandbox reader cannot
  re-run it. The namespace stays server-managed everywhere: each run prunes what
  it did not write, so a revoked item leaves — and because one chat workspace
  is shared by every session of a user (and every api/worker process on a
  role-split instance), the write+prune runs under a cross-process lock: it
  updates a set, so per-file atomicity alone let two overlapping convergences
  prune each other's files. Co-drive sessions are deliberately
  excluded (they link no personal workspace, and "the caller's memory" has no
  single answer for a session several people drive) and reach the library
  through the intersection-gated `knowledge_search`. A **scoped agent's** session
  is narrowed rather than given its caller's set: the rules file is delivered
  content, so it resolves for the session's effective identity — the same
  `content_principal` resolver the marketplace overlay uses, now shared between
  them — and an agent whose `memory_mode` reaches one memory domain starts its
  turn holding that domain's rules and no others. Both paths fail closed: an
  identity that cannot be resolved delivers nothing. The sandbox `CLAUDE.md`
  regains its Corporate Memory section, worded for a reader who cannot run
  `agnes pull`. Issue #2293; see `docs/corporate-memory-governance.md` →
  *Where the rules actually land*.
- **A revoked corporate-memory item stops being delivered.** Required status and
  the required *tier* are two fields since v49 (`status` and `is_required`), and
  `POST /api/memory/admin/revoke` moves only the status — so every
  `is_required=TRUE` selection kept returning a revoked item and `agnes pull`
  wrote it back into each analyst's `.claude/rules/` on the next sync, against
  the governance docs' own promise that "revoked items are automatically removed
  on next sync". One predicate (`item_is_withdrawn`) now gates all three
  distribution surfaces — the JSON bundle, the per-domain markdown and the
  manifest md5 they must agree with — so an item an admin retired (`revoked` or
  `rejected`) leaves. `pending` and `expired` deliberately still ship: neither
  is a retirement. "A required item ships whatever its status" was a reviewed
  decision the provenance header is worded around, and passing a `review_by`
  date queues an item for re-review, where the governance docs promise a
  mandatory item "stay[s] distributed until admin acts (no surprise removals)".
- **A corporate-memory note with no body no longer takes every other rule down
  with it.** `knowledge_items.content` is nullable (only `title` is NOT NULL),
  and `item.get("content", "")` does not defend against that — the default
  applies to a missing key, not to a key holding NULL — so one contentless note
  raised in BOTH the bundle's token estimator and the renderer. Every caller
  answers a raise by dropping the whole bundle, which meant `GET
  /api/memory/bundle` failed outright, a chat session silently got none of its
  corporate memory, and `agnes pull` reported its memory-bundle stage failed.
  The note now renders with an empty body under its heading, which is the honest
  rendering of a note with no text.
- **A revoked item can no longer hide a live one.** The withdrawn-status filter
  ran in Python, after the repository's `ORDER BY updated_at DESC LIMIT 1000`,
  so withdrawn rows that happened to be newer consumed the window and an older
  live required note fell out of every bundle. `list_items` grows an
  `exclude_statuses` parameter (both backends, with cross-engine contract
  coverage) that removes them before the ordering and the limit; a NULL status
  is never excluded, matching the predicate it is paired with. The manifest's
  per-domain `required_count` is now derived from that same delivered set
  rather than from a second, independently-written status test — it reported
  `0` for a domain whose `pending` or `expired` required rule was shipping.
