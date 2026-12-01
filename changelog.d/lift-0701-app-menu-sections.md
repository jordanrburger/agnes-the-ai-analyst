### Internal
- Migration `0701_app_menu_sections` now follows `0692_session_claude_account` and `0702_chunks_missing_embed_index` is the merge point of both lines, so a patch release on `release/2026.49` can carry the app menu section without a broken revision chain. No table changes; the table is created by `0701` exactly as before.
