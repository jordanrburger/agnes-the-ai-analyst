### Internal
- **A browser-driven demo of the autonomous coding agent** under
  `tests/e2e/demo/` (gated by `AGNES_DEMO=1`, never collected by pytest): a
  local git smart-HTTP server standing in for github.com, mock GitHub and
  Linear MCP servers that record the bearer token of every call, and a driver
  that follows `docs/agent-recipes/autonomous-coding-agent.md` from the admin
  CLI through the `/agents` builder to a signed Linear webhook, a pushed
  branch, a draft pull request and a status comment.
- **The fake agent runs multi-step scripted turns** (`__script__:` followed
  by a JSON list of `bash` and `mcp` steps; `AGNES_RUNNER_FAKE_AGENT` only). A
  Bash step goes through the approval gate and runs in the sandbox with the
  git broker's `insteadOf` rewrite in its environment. That is what lets an
  E2E test clone and push through `/api/broker/git` without an LLM.
