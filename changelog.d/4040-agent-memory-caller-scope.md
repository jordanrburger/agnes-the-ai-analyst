### Changed
- **BREAKING** **A shared agent's memory notebook no longer reaches colleagues
  by default.** Every note now records whose run wrote it. A colleague who runs
  an agent you shared gets only the notes their own runs wrote and the notes you
  chose to share, so a note saved while you ran the agent can no longer carry
  data to someone who cannot read it. Your own runs still use every note. Share
  a note with `agnes agent memory share <slug> <memory-id>` (or `PATCH
  /api/v1/agents/{id}/memories/{memory_id}` with `{"action": "share"}`), and
  take it back with `unshare`. Existing notes count as written by whoever had
  the conversation they came from; a note with no conversation counts as the
  owner's. A run of a colleague's can also no longer replace a note it did not
  write. Sharing needs a Postgres-backed instance; on DuckDB, colleagues get
  no notes at all. See the Agent memory section of the agents guide.
