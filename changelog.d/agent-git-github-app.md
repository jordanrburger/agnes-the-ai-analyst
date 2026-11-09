### Added
- **An agent's git credential can be a GitHub App.** Store the App's private
  key with its App ID and installation ID (`agnes agent credential set
  --git-host github.com --github-app-id … --github-app-installation-id …
  --private-key-file …`); the git broker then mints a one-hour installation
  token for each request, limited to the one repository and to `contents:
  write`, so no long-lived token is stored and pushes are attributed to the
  App. Behind the rollout switch `features.agent_git_github_app` (off by
  default). See `docs/agent-credentials.md`.
