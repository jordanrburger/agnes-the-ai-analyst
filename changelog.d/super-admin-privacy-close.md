### Changed
- **With super admin mode on, only a super admin reaches other people's private
  content.** A Content admin now opens someone else's artifact (and the
  `view=instance` list), collection and its files, collection- and data-app-derived
  tables, data app, private store item or agent template, and another person's
  agent (detail, notebook, instructions, voice settings, runs' prompt and outcome)
  only as owner, grantee or collaborator. Sharing or granting such an item,
  transferring an agent, artifact or data app, granting `memory_domain_curation`,
  changing the members of a curator group, and the ops-export setup and token are
  super admin only. Job payloads, suggested-action texts, `cwd` and
  `friction_tags` of other people's telemetry rows, Open Knowledge Questions and
  Conversation Topic names in the knowledge impact view need Transcript access;
  `POST /api/jobs` refuses an `agent_response` for another person or their chat.
  Problem reports filed from a transcript or audit log page are hidden from
  Content admins, carry no screenshot to the operator webhook, the public link or
  the support tracker, and the dialog offers no screenshot there; issues session
  analysis files are no longer mirrored outside the instance. Nothing changes
  with the mode off. See `docs/RBAC.md` → *What a content admin keeps and loses*.

### Fixed
- **A personal access token can no longer take over someone else's telemetry
  session.** A verified sender posting another person's claimed, assigned or
  unassigned session id is refused as an owner conflict instead of becoming its
  owner, so the session cannot be downloaded through `/profile/sessions`. The
  owner confirming their own claimed session still upgrades it to verified.
