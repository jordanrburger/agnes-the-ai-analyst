### Internal
- Migration `0697_passthrough_tool_names` now follows `0692_session_claude_account`, `0701_app_menu_sections` follows `0697_passthrough_tool_names`, and `0698_agent_flags` is the merge point of both lines, so a patch release on `release/2026.49` can carry the passthrough tool rename together with the app menu section. No schema or data change.
