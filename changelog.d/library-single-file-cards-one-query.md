### Fixed
- The Library pages (`/library`, `/marketplace`, `/data-packages`, `/memory`) no longer read each one-file collection's file with its own query. An instance where most chat uploads are one-file collections paid one Postgres round trip per such card on every page load; the files now come from one query.
