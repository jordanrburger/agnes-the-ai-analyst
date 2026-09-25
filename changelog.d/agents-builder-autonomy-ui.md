### Added
- **The `/agents` builder now configures an agent's unattended runs** — five
  owner-only sections after Schedules, each over its existing API:
  **Triggers** (create a signed webhook trigger with a verifier, prompt
  template and event filter; the signing secret is shown once with a copy
  button; copy the fire URL, enable/disable, rotate, delete, and expand the
  recent deliveries — plus a notice while the instance's inbound-trigger
  switch is off), **Unattended approvals** (per tool, or every tool of an MCP
  source, run without asking when nobody is watching; mutating tools are
  flagged with the `allow_mutating` caveat), **Credentials** (give the agent
  its own MCP-source or github.com token, write-only; replace or remove it),
  **Execution** (sandbox template, extra egress hosts, max turns, tool timeout
  and run budget, each shown against the admin's ceiling, with a note when a
  lowered ceiling has clamped a saved value) and **Runs** (recent runs with
  status, trigger, duration, cost, a transcript link and any reported external
  outcome). On an instance still on the DuckDB app-state backend the sections
  say they need Postgres instead of failing; a shared agent's builder shows
  none of them.
