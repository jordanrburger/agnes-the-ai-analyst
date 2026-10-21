### Fixed
- **An admin viewing Agnes as someone else now leaves a record of what they
  read.** Opening that person's own conversations, uploads, profile and other
  records while in view-as writes `view_as.read` on the admin's trail (one row
  per record per five minutes, naming the person and the route), and reads the
  audit fallback writes during view-as are no longer attributed to the person
  being viewed. Privacy and Access docs say so.
- **Per-person telemetry reads are audited.** The raw telemetry event query
  (`usage.events_query`), one conversation topic (`session_analysis.topic_view`),
  the adoption ranking of people (`adoption.top_users`) and one person's adoption
  trend, skills and tools (`adoption.user_detail`) now write an audit row; a
  posture guard refuses `ui_support` on per-person admin reads.
- **Admin reads replayed from a chat sandbox are told apart from a click.** The
  `broker_admin_read_replayed` row names the admin, and every row a brokered
  request writes carries `client_kind` `broker` and the chat session id.
