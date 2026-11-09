### Added
- **Agents pass work along in chains.** Behind the `agent_handoff_chains` switch, an agent can hand work to any
  agent you may use, and that agent can hand part of it on. The first time one agent hands work to another you
  allow it once in the chat ("Allow Pipeline Watch to message Deal Desk?"); after that it runs on its own. The
  chain shows as one line ("Pipeline Watch → Deal Desk → Finance Desk") with a Stop that stops every agent in it,
  a handoff back to an agent already in the chain is refused, and the agent panel's Handoffs tab shows each step.
  See [/documentation/agent-handoffs](/documentation/agent-handoffs).
