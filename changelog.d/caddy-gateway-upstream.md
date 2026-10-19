### Added
- **The shipped Caddyfile can front a split `gateway` / `api` topology without a fork.** `AGNES_GATEWAY_UPSTREAM` routes the chat WebSockets, the notifications WebSocket, the Slack webhooks and Chat Channel thread posts; `AGNES_API_UPSTREAM` takes everything else. Both default to `app:8000`, so a single-process deployment is unchanged. See `docs/DEPLOYMENT.md` → *Load-balancer routing rule*.

### Fixed
- **A chat session's BigQuery scan budget now counts every scan, whichever process ran it.** The running total lives in the coordination backend instead of each process's memory, so with several API processes a session can no longer scan its budget once per process, and the admin chat debug view reports the real total. On the single-process default nothing changes.
