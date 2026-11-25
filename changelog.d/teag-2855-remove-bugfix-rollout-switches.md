### Fixed
- **Twenty-three bug fixes that waited behind a rollout switch now apply on every instance.** Each was shipped
  default-off, so an instance kept the defect until an admin found and turned on its switch. The switches are gone
  and only the fixed behaviour remains:
  - Access and privacy: access policies apply to Preview data and snapshots of live tables instead of refusing them;
    a paused admin is filtered by table access policies like an analyst; `session_content_export: false` also marks
    live session telemetry private.
  - Fact extraction and graph: an empty reply on a long document no longer erases its facts; nodes whose id prefix
    spells their type differently are kept; long tables are read in parts; the per-document ledger is kept in rows;
    a graph read of one relationship type in document mode stays under the time limit.
  - Corporate memory: re-reads keep evidence whose quote is still there and leave unchanged conversations as they
    were, earlier captures are reconciled, check verdicts are scored fairly, budget-stopped checks recover, group
    items are checked as that group, and Health & impact shows consistent numbers over interactive conversations
    only.
  - Chat and agents: knowledge search returns only results that match; large MCP tool results are shortened;
    Store review reads up to 256 KB of a bundle instead of 50 KB, and a bundle it could not read in full waits
    for an admin; a channel answer drops the agent's lead-in line; settings changes from
    chat follow the approval level; a timed-out approval card stays with Try again; a chat schedule uses the
    browser's time zone for a person without one.

### Removed
- The rollout switches `access_policy_remote_surfaces`, `admin_pause_covers_reads`, `telemetry_honours_content_export`,
  `extraction_facts_empty_reply_guard`, `extraction_facts_canonical_id_prefix`, `extraction_facts_table_parts`,
  `extraction_facts_ledger_rows`, `graph_type_first_edges`, `knowledge_search_relevance_floor`,
  `memory_keep_unchanged_capture`, `memory_keep_quoted_evidence`, `memory_reconcile_earlier_captures`,
  `memory_check_fair_scoring`, `memory_check_recovery`, `memory_group_checks`, `memory_impact_honest_numbers`,
  `memory_impact_interactive_only`, `mcp_passthrough_cap`, `store_review_gates`, `channel_answer_scratch_filter`,
  `settings_follow_approval_level`, `approval_ask_again` and `chat_schedule_browser_timezone`. A value left for one of
  them in `instance.yaml` or the server-config overlay is ignored.
