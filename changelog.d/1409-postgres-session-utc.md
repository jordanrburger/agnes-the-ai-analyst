### Fixed
- **Times written by Postgres are UTC regardless of the server's time zone.**
  Agnes now pins every Postgres connection to UTC, so a column without a time
  zone (data apps, among others) no longer stores the database server's local
  time. On a Postgres server not set to UTC, a freshly linked app showed
  "in 60 minutes" in the Artifacts list; it now shows "now". Rows written
  before the upgrade keep their old value.
