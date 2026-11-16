### Added
- **A workflow agent step reaches only the websites its workflow lists, and can read pages there.** With
  `features.workflow_step_network` on, every agent step's sandbox gets its own network whose only way out is a small
  proxy started for that step: it lets through the hosts the step lists in `profile.egress_allow` (within the agent's
  own internet access and the operator's `agents.execution.allowed_egress_hosts`) and the Agnes server, nothing else.
  A step without a list reaches no website. A step with a list gets a `web_fetch` tool for those hosts; trying another
  host fails the step. The network and proxy end with the step. A workflow with such a step needs a person's approval
  on every outside write. Off by default. See [Workflows](/documentation/workflows#which-websites-an-agent-step-may-reach).
