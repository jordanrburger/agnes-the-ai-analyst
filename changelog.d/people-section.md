### Added
- **People: who is who, whom they report to, what they answer for, and the agents
  under each person.** Behind the new `people` rollout switch (needs the
  directory switch on, Postgres only): `/people` searches by name, title, unit or
  a line of someone's Job Description, with the views Everyone, My unit and Leads,
  a unit filter and a toggle that mixes in the agents you may run; a person's page
  shows their manager and reports, their Job Description, what the records say
  they own, their agents and how many people those agents helped; Units lists the
  company as a list or a tree of people and agents. Guide: [People](/documentation/people).
- **Your Job Description.** Write what you own and should be contacted about, with
  Responsibility lines that search uses to find you; turn the helped count on your
  card off if you prefer. `GET`/`PUT /api/directory/me/job-description`,
  `agnes directory job-description`, MCP `directory_job_description_set`.
- **An agent's place.** An agent can sit under another agent of the same person,
  in a directory unit other than its owner's, and have a backup (an Agent Contact
  marked as backup). The owner sets them on the agent's page, in the Place
  section with Undo in the toast (`PUT /api/v1/agents/{id}` takes
  `parent_agent_id`, `unit_path` and `backup_user_id`), or from chat as Settings
  Changes with Undo through `agent_settings_update`; agent responses gain
  `accountability` (owner, backup, parent, unit, the escalation owner → backup →
  owner's manager, the agents under it). Placing an agent never moves access or
  accountability.
- **Help Records.** Behind the new `capabilities` rollout switch, which needs
  `people` on: an agent records in one line that it helped the person it
  works for (`record_help`, `POST /api/v1/help-records`, `agnes help-records`),
  rate-limited; the helped person confirms, declines or hides it from the Inbox;
  confirmed records count on the owner's card for ninety days, and only the two
  people see the line. Off, the routes answer `409 capabilities_disabled` and the
  tools are hidden.
- **Helped counts can be turned off for the whole instance.** The Instance
  settings key `capabilities.help_counts` (default on) hides every helped count
  on person cards; the records stay.
- **Groups left out of the People section.** The Instance settings key
  `people.hidden_groups` names groups, external guests for example, whose
  members are not listed, not counted in the units and not found by others;
  their own card tells them.
- **Transferring an agent detaches the agents under it.** They stay with their
  owner and keep their own unit, so an agent never sits under another person's
  agent; the transfer answer, the CLI and the MCP tool name them.
- **Correction reports and orphaned agents.** A person reports a wrong manager,
  unit or title (`POST /api/directory/corrections`, `agnes directory correction`,
  MCP `directory_correction_report`); admins apply it as an admin edit that a
  later import does not overwrite, or decline it. Agents whose owner was
  deactivated are listed with their backup and the owner's manager as candidates
  for the existing transfer. Both are Needs-you items in the admin queue and on
  the new Admin → Directory page (`/admin/directory`), which lists the directory
  sources, lets an admin Review and apply or decline each report (a hundred at a
  time, with Show more; `agnes admin directory corrections --limit --offset`), and Transfer
  each orphaned agent to its backup or the former owner's manager on its own.
- **For agents and scripts.** `GET /api/directory/people` and `/units`,
  `agnes directory search|units`, MCP `directory_search` and `directory_units`;
  `directory_person` answers with the Job Description, the agents and the helped
  count, read as the person the agent runs for.
