### Fixed

- Slash commands typed in chat (web, Slack, Telegram, agent API) are now counted in usage telemetry and in marketplace plugin usage. A command the agent answers by invoking the matching skill is counted once. Existing chat transcripts are re-processed once to backfill the counts.
