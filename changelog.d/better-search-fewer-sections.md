### Changed
- **Better search is faster under load:** a search sends the database only each candidate artifact's best sections and checks for stale index entries after the response, at most once a minute per process. Results stay the same. A changed artifact can wait up to a minute longer for its sweep when no other event queued it. Only with better search on.
