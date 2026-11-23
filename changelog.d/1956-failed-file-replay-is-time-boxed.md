### Fixed

- A SharePoint content-delta run that retries previously failed files no longer holds up new changes until the whole backlog is replayed. The replay now stops after `extraction.retry_replay_budget_s` (900 s by default, editable in `/admin/server-config`), saves its progress and reads the change feed; the next run starts with the files that were tried longest ago, so a large backlog is worked through over several runs. The `replayed failed items` log line gains `time_boxed` and `budget_s`.
