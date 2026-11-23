### Fixed
- **A workflow reads with a connection's tool only after an admin marked it read-only.** The read-only flag a
  tool got at registration came from the connected server itself, and `tool.read` and an agent step's
  `$bindings.<connection>.<tool>` trusted it: no approval, no disclosure destination, and live in a test run.
  Now an admin marks a tool with `agnes admin mcp tool update <tool_id> --no-mutating` (or the same `PUT` on
  `/api/admin/mcp-tools/{tool_id}`), and any other tool is a change: `tool.write` with an approval, simulated in
  a test run. Readiness names the command. An active workflow that read with an unmarked tool stops before
  calling it until an admin marks the tool and the owner activates again.
- **A workflow step's tool arguments are checked against the tool's input schema in a bounded child process.**
  The schema comes from the connected server, so a hostile `pattern` could pin the engine's CPU; it is now
  evaluated like every schema Agnes did not write, and one that cannot be evaluated in its CPU bound fails the
  step.
- **An Editor tests only a workflow version the owner saved or one that was activated.** A test run reads with
  the owner's access, so a version an Editor saved and nobody activated is refused (`403 owner_must_test`) until
  the owner tests or saves it. **Test this version** stays disabled with that reason, and `agnes workflow show`
  and MCP `workflow_show` say it too. The owner still tests any version.
