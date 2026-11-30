### Fixed
- **What a deactivated person owns stops acting for them.** A hosted data app in
  **Viewer** mode refuses data requests while its owner is deactivated
  (`401`, "The app's owner is deactivated"); before, it kept serving data under
  the owner's grants. An agent schedule of a deactivated owner starts no run and
  shows **Owner deactivated** instead of queueing a run that was refused every
  tick, and a delivery to such an agent's inbound trigger is refused with
  `403 agent_owner_deactivated`. A workflow schedule starts no run while the
  workflow's owner is deactivated or missing, and a call to its webhook or Jira
  trigger is recorded as ignored. An artifact's webhooks send
  nothing while its owner is deactivated. Everything resumes when the account
  is active again or the item has a new owner; apps bound to a service account
  are not affected.
