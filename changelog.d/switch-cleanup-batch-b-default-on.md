### Changed
- **Twelve finished features are on by default.** An instance that never set these switches
  gets them with this release; one that set a switch to `false` in `instance.yaml` or Server
  configuration keeps it off, and an admin turns any of them off there:
  - Telemetry gone quiet on the Telemetry page and in `agnes telemetry status`
    (`features.quiet_telemetry`), and the Telemetry health page (`features.telemetry_health`).
  - Telemetry inbox batches processed in groups of up to 32 when store-first ingest is enabled
    (`features.otlp_grouped_drain`).
  - Download of a session received over telemetry in the Activity center
    (`features.telemetry_session_download`).
  - `/agnes-private` in every folder, picked up on each person's next `agnes update`
    (`features.agnes_private_everywhere`).
  - The Skills section of the Activity center leaderboard, still only while the leaderboard is on
    (`features.activity_skills`).
  - Open counts of every artifact and app shown to everyone who can see the item, and the Apps
    page of the Activity center (`features.open_counts`).
  - Full-screen diagrams in chat answers and guide pages (`features.diagram_full_screen`).
  - Server resources on the admin dashboard and in `agnes admin resources`
    (`features.admin_server_resources`).
  - Vault-stored git tokens for private semantic sources
    (`features.semantic_source_vault_token_enabled`).
  - Policy previews of a live BigQuery table run on BigQuery
    (`access_policies.native_preview_enabled`).
  - Admin reads in an admin's own web chat, which still needs admin reads inside the chat sandbox
    (`features.chat_admin_reads`).

### Fixed
- **An admin's own web chat lists MCP tools under the rights a tool call has.** With admin
  reads on, the tool list shown to the chat followed the admin's full rights while a tool call
  did not, so the chat saw tools no group grants it.
