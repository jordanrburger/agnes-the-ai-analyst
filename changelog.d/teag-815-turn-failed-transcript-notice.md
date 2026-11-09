### Fixed
- **An agent run transcript now says why a failed turn stopped.** A turn refused by the run budget
  or the agent's monthly token budget, or one that failed for another reason, shows its error
  message as a notice in `GET /api/v1/agents/{slug}/runs/{run_id}/transcript`, the
  `agent_run_transcript` MCP tool, `agnes agent run show --transcript` and the
  `agnes chat transcript` export, as web chat already did. Before, a turn refused before it wrote
  anything came back empty.
