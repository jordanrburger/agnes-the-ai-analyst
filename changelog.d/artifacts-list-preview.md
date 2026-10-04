### Added
- **An opt-in alternative Artifacts list at `/artifacts-preview`.** Collections,
  topics, people and agents sit in one sidebar, final documents are listed on
  top, each row shows up to two topics taken from the summary keywords, and an
  inspector panel shows the details. The page has a thumbs up/down vote with an
  optional comment so the team can decide whether it replaces `/artifacts`. It
  appears only while the new live switch `features.artifacts_list_preview` is on
  (off by default, editable in `/admin/server-config`); a dismissible banner on
  `/artifacts` then invites every user and carries their current search and
  filters. Postgres only. See the user guide page "The new Artifacts page".
- **Artifacts list filters and counts.** `GET /api/artifacts` can filter by the
  creating agent (`agent`), your own agent-made artifacts (`made_by_agents`) and
  watched artifacts (`watching`); rows carry `head_topics`, an `access_label`
  and `created_by_agent_name`. The new `GET /api/artifacts/facets` (also
  `agnes artifact facets` and the `artifact_facets` MCP tool) returns the counts
  behind a browse sidebar, computed only over artifacts the caller can open.
- **UI preview feedback.** Visits and one vote with an optional comment per
  person are stored via `POST /api/ui-previews/{key}/visit` and
  `PUT /api/ui-previews/{key}/feedback`; admins read the summary with
  `agnes admin ui-preview feedback artifacts-list`. Agent and co-session
  credentials are refused with `403 person_required`.
- `/artifacts?new=1` opens the New artifact dialog.

### Changed
- Agent and co-session credentials that filter the artifacts list by a personal
  tag now get `400 person_only_filter` (was `tag_filter_person_only`); the same
  code covers the new `watching` and `made_by_agents` filters.
