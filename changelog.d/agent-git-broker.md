### Added
- **Agents can clone, fetch and push GitHub repositories from their sandbox
  under their own `git` credential, without the token ever entering the
  sandbox.** A new git broker (`GET|POST /api/broker/git/{host}/{owner}/{repo}/{path}`)
  relays git smart-HTTP to `github.com` and attaches the agent's stored token
  server-side; the repository must match the credential's `allowed_repos`,
  both directions are streamed, and every call is audited as
  `agent.git.fetch` / `agent.git.push`. In a native chat sandbox an ordinary
  `git clone https://github.com/<org>/<repo>` is rewritten through the local
  relay automatically when the agent holds a git credential; the embedded
  engine gets a `git` ticket from `/api/kai/tickets`, a `git: true` flag in
  its `sandbox_profile` claim, and reaches the broker at the new
  `HOST_BROKER_GIT_URL`. See `docs/agent-credentials.md` → *Git broker*.
