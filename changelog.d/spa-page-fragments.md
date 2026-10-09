### Internal
- The SPA route list, the frontend gate manifest and the mirror registry are now one JSON file per page under `web/pages/`, so pull requests that work on different pages no longer edit the same file. Each file also records the page's migration status, and `scripts/spa_status_table.py` prints the whole migration as one table.
