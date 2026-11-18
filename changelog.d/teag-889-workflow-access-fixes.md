### Fixed
- **Only the owner hears about handing a workflow over.** Someone else who names themself as the new
  owner now gets "only the workflow's owner hands it over" instead of "the workflow already belongs to
  you".
- **Deputies and new owners can be named by email.** `agnes workflow deputy add|remove`, `agnes workflow
  handover --to`, the matching MCP tools and the REST routes take an email as well as a user id. A
  person who cannot be found gets a message saying to name them by email or user id.
- **A deputy who tries to stop a run is told why it is refused.** Stopping a run answers `403` with
  "only an Editor of the workflow or the person who started the run can stop it" to anyone who can open
  the run but may not stop it, such as a deputy or a person who can only settle one of its actions.
  It used to answer `404 run_not_found`.
- **A deputy who tries an owner-only action is told why.** Activating, handing over and other owner-only
  actions answer `403` with the reason to an active deputy, even when the workflow is not shared with
  them; they used to get `404 artifact_not_found`. Anyone else still gets the single `404`.
- **Admins can read and stop an instance workflow's runs in every mode.** With `agent_workflows_engine`
  off they used to get `403`.
- **The workflow list no longer shows instance workflows to people who are not admins**, even when one
  was shared with them. The web page and MCP `workflow_list` follow it.
- **Workflow authority routes give one answer for a workflow you cannot open.** An unknown id, another
  person's workflow and an instance workflow now all answer `404 artifact_not_found`, so the answer no
  longer tells whether a workflow exists.
- **The new owner of an artifact keeps no end date from their earlier share.** A previous owner who
  stays an Editor keeps that access without an end date.
- **An admin who moves a workflow is in the audit log.** Single and bulk admin transfers write a
  `workflow.handover` row that records who moved it and how many approvals, tasks, consents and
  deputies the handover ended.
- **Offering a workflow to someone points at the workflow's own handover**, which the owner does from
  the workflow page or with `agnes workflow handover`, instead of telling them to ask an admin.
- **Handover and deputy notices open the workflow page** instead of the generic artifact viewer.

### Internal
- A workflow row can no longer be created for an artifact that is still being imported.
