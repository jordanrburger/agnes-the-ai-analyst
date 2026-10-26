### Changed
- **With super admin mode on, only a super admin reaches other people's private
  content.** A Content admin now opens someone else's artifact (no admin level,
  no `view=instance` list), collection and its files, collection- and
  data-app-derived tables, data app, unpublished store item or agent template,
  and another person's agent (detail, notebook, instructions, voice settings,
  runs' prompt and outcome) only as owner, grantee or collaborator, and cannot
  add a derived table of someone else's to a data package. Sharing or granting
  such an item, transferring an agent, artifact or data app, granting
  `memory_domain_curation`, changing the members of a curator group, and the
  ops-export setup and token are super admin only. Job payloads,
  suggested-action texts, `cwd` and `friction_tags` of other people's telemetry
  rows, Open Knowledge Questions and Conversation Topic names in the knowledge
  impact view need Transcript access; `POST /api/jobs` refuses an
  `agent_response` for another person or their chat. Problem reports filed from
  a transcript or audit log page are hidden from Content admins, reach the
  operator webhook only as a neutral "restricted report" line and the support
  tracker not at all, their public screenshot link stops working, and the
  dialog offers no screenshot there; issues session analysis files are no
  longer mirrored outside the instance. Nothing changes with the mode off. See
  `docs/RBAC.md` → *What a content admin keeps and loses*.

### Fixed
- **A personal access token can no longer take over someone else's telemetry
  session by its id.** Telemetry posted with a token for a session that
  already exists for another person (claimed, assigned, or unassigned with a
  client identity that is not the sender's) is refused as an owner conflict
  instead of making the sender its owner, so the session cannot be downloaded
  through `/profile/sessions`. The owner confirming their own session, and an
  upload of the session's own transcript, still adopt it.
- **An admin who paused their elevation no longer reads another person's
  unpublished store item or its markdown.** The store's admin pass-through now
  honours the pause like every other admin gate, in both states of super admin
  mode.
