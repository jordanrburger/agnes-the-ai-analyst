### Internal

- Session telemetry ingest writes its rows in batches: new client-session events, projected `usage_events` and `usage_turns` go to Postgres as one prepared statement executed over the whole batch instead of one parsed statement per row, and the statements the per-event merge path still runs are built once per process. Measured on 20 000 events: CPU in the app process drops from 1.7 s to 0.3 s for a fresh append, from 1.3 s to 0.2 s for the usage-event projection and from 1.0 s to 0.1 s for the turn projection.
