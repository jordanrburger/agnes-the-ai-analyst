### Fixed
- **An admin viewing Agnes as someone else now leaves a record of what they
  read.** Opening that person's own conversations, uploads, profile and other
  records while in view-as writes `view_as.read` on the admin's trail (one row
  per record per five minutes, naming the person and the route), and reads the
  audit fallback writes during view-as are no longer attributed to the person
  being viewed. The Privacy and your data and Admin access guides say so.
- **Per-person telemetry reads are audited.** The raw telemetry event query
  (`usage.events_query`), the telemetry headline numbers filtered to one person
  (`usage.kpis`) and the telemetry filter values that list active people
  (`usage.facets`), the session browser's filter values (`admin.sessions_facets`)
  and its headline numbers filtered to one person (`admin.sessions_kpis`), one
  conversation topic (`session_analysis.topic_view`), the
  adoption ranking of people (`adoption.top_users`) and one person's adoption
  trend, skills and tools (`adoption.user_detail`) now write an audit row; the
  event query and both headline rows name the person filtered on in
  `params.username`, and a posture guard refuses `ui_support` on per-person
  admin reads.
- **Admin reads replayed from a chat sandbox are told apart from a click.** The
  `broker_admin_read_replayed` row and the broker's refusal rows for a sandbox
  request (`broker_admin_route_rejected`, `broker_path_rejected`,
  `broker_session_route_rejected`, `broker_action_mode_path_rejected`) name the
  person behind the session. The replayed row is written after the route
  answers, with its status, so a replay the route refused reads as denied. Every
  row the replayed route writes carries `client_kind` `broker` and
  `params.broker_session_id`.
