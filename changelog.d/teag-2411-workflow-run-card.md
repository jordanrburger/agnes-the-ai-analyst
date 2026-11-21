### Added
- **Ask your agent in the web chat to run a workflow, and start it with one click on its Run card.**
  The agent shows the workflow's title, active version, goal, form fields and budget cap with
  **Run** and **Test run**; your click starts the run with your own rights, so the agent never
  starts one itself. A button you may not use says why, the card links the run it started, and a
  workflow you may not run is refused with the reason. In Slack, Teams and Telegram the agent
  gives a link to the workflow's page instead. New MCP tool `workflow_run_offer` and
  `GET /api/workflows/{id}/run-card`. See [Workflows](/documentation/workflows).
