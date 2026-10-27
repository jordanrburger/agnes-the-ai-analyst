### Added
- **A worked workflow template for a campaign with a partner email.** The workflow designer skill now ships `campaign-with-partner-email.yaml`: analysts fed by a data query and a collection search, a compliance check that can end the run, a rework block with a reviewer-or-owner hand-off, a human step, a Jira issue and an email sent in the sender's name with a reply check. The designer agent can start from it; see `app/user_docs/workflows.md`.

### Changed
- **Workflows can now send data-derived text by email and route partner replies on.** Data read from a table or collection may reach an email recipient (or a Jira project), and a reply read from the mailbox may reach Slack, Jira or an artifact. Each pair needs the owner's acknowledgement at activation, and the sender's consent covers the new sources. Behind the existing `workflow_data_reads`, `workflow_email_send` and `workflow_jira_actions` switches.
