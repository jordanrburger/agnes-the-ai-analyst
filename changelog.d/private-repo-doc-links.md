### Fixed
- **Help links in the web UI no longer lead to a 404.** The install page, the
  *Add data* wizard and the admin *Server config* page linked to documentation
  on a repository customers cannot open. The help now lives on the instance:
  the Slack app manifests (HTTP and Socket Mode) render in the page with this
  instance's host already filled in, the external SSO section carries its setup
  checklist with the exact redirect URI to register, the install page spells
  out the headless/CI environment variables, and the wizard's Collections and
  Jira cards say what to do inline. The Jira card now names the real webhook
  route, `/webhooks/jira`. A guard test fails if a shipped web file links to
  the repository again.
