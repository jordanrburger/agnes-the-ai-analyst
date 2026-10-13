### Changed
- **The artifact-publisher plugin (1.7.0) now offers the instance's design
  systems** before writing a new artifact, instead of using one only when the
  user names it, so seeded design systems are found without browsing `/ds`.
- **The artifact-live-data skill explains the Data panel** — each option, what
  an author or an admin has to do for it, and what its messages mean — and
  sends the user to the panel's *Technical account* list instead of asking for
  a service-account id they cannot know. It also says that shared data cannot
  yet read BigQuery tables read under each person's own account, and to use
  per-reader data for them.
