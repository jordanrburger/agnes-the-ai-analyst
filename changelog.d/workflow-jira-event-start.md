### Added
- **A workflow can start when a Jira issue is created.** A workflow that says `trigger: {event: {jira: issue_created, site: "acme.atlassian.net", project: SUP}}` starts a live run for each new issue in that Jira Cloud project once its owner turns it on (Settings tab, or `agnes workflow webhook-trigger arm --provider jira`) and adds the shown address and secret to a Jira webhook. The run's input is a short summary of the issue (key, type, summary, description as plain text, reporter, link), handed to agents as content, never as instructions. Each issue starts one run at most, even across reactivation; other projects, sites and events are ignored, and issues created while the workflow is paused are dropped. Needs `agent_workflows`. Docs: `app/user_docs/workflows.md`.

### Changed
- **The open-run limit of a webhook start counts live runs only.** An open test run or a run nested in another no longer blocks signed calls from starting a workflow.
