### Fixed
- **A tool row in the transcript now says whether you approved it, in cloud
  chat too.** Approval frames from the sandbox runner carry the CLI's
  `tool_use_id`, so the decision is stamped onto the tool call it gated —
  live, on reload, and in the persisted message. Before this only the
  `kai-agent` provider recorded it: the native runner's `appr-…` request ids
  match no tool call, so every Bash, MCP and plan decision it took looked
  ungated. The agent API's `APPROVAL_REQUEST` / `APPROVAL_RESOLVED` events
  carry the id too, when there is one. A call allowed from an earlier "allow for
  session" now closes with a cardless resolution marked `remembered`, so its row
  says which decision let it through instead of looking ungated.
