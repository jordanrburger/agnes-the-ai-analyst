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
  through the intersection-gated `knowledge_search`. The sandbox `CLAUDE.md`
  regains its Corporate Memory section, worded for a reader who cannot run
  `agnes pull`. Issue #2293; see `docs/corporate-memory-governance.md` →
  *Where the rules actually land*.
