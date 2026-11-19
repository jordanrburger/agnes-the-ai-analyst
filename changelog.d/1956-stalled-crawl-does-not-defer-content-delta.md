### Fixed

- A SharePoint crawl whose last checkpoint is older than `extraction.stall_after_s` (900 s by default, the same threshold the extraction dashboard uses for "stalled") no longer holds back the content delta of the connection's drives. Before, a crawl that hung kept every drive of the connection from syncing until someone cancelled it. The content delta logs `stalled crawl ignored` with the run id, phase and checkpoint age.
