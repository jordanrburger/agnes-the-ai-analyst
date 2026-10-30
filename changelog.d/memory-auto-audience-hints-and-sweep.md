### Added
- **Automatic memory approval can apply team knowledge.** A new
  `corporate_memory_v2.auto_audience_hints` setting (Corporate memory →
  Knowledge applied automatically in `/admin/server-config`) lists the audience
  hints a proposal may carry and still apply under `approval_policy: auto`:
  `org-wide` (the default, so nothing changes until an admin opts in) and
  `team`. Knowledge about one person always waits for a reviewer. A team-hinted
  item applied this way keeps its proposal's scope, usually everyone, without a
  reviewer narrowing it to a group. See `docs/corporate-memory-v2.md`.

### Fixed
- **Verified memory proposals no longer wait forever after the approval
  settings change.** Every memory check tick now offers waiting `verified`
  proposals to the approval policy again (oldest first, at most 20 a pass), so
  a proposal verified before an admin switched to `auto`, lowered the number of
  people who must agree or allowed `team` is applied on the next tick. Nothing
  is re-checked and under `review` nothing applies. Every automatic apply now
  writes a `memory.proposal_decide` audit row with `decided_as: policy`.
