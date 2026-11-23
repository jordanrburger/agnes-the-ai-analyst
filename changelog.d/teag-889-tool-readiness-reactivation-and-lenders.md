### Fixed
- **A workflow whose connected tool changed can be activated again.** When an
  administrator changes a tool's inputs, or whether it counts as a change, the
  active version still stops before calling it, but readiness no longer blocks
  the activation that fixes it. The Readiness tab shows "Tool changed since
  activation" with a link to activate the version, which pins the tool as it is
  now, and the version reads "Ready to activate" instead of "Active" until then.
  See [Workflows](/documentation/workflows).
- **A connection lent to a workflow is checked against the lender's tool
  grants.** A `tool.read` or `tool.write` step on a connection someone lends
  runs with their account, so readiness now checks that the tool is granted to
  them, not to the workflow's owner. An agent step that reads from a lent
  connection, with one of its actions or tools, still reads with the owner's
  own account: readiness now says so when the owner has no access to that
  connection, and no longer asks the lender's consent to cover such reads.
- **Checking a workflow's readiness no longer notifies anyone.** Reading it, also
  as a deputy or through the workflow designer, used to send "asks you to lend"
  notifications in the owner's name. Now the owner asks with **Ask lenders** on
  the Readiness tab, `agnes workflow consent ask` or the MCP tool
  `workflow_consent_ask`; a refused activation still asks, and each person is
  notified once per missing consent until the workflow's consents or owner
  change.
