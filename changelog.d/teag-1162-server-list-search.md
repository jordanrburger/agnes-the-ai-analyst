### Added
- **Search on the wallet, issue report and store moderation lists.** Wallet
  Purchases, Mandates, Notices and Purchased Access, Issue reports, My reports
  (including Assigned to my teams and Shared with me) and the Pending agent
  shares and Verification requests on Store moderation now have a search box
  that looks through the whole list on the server, not only the rows already
  loaded. Every word must appear, in any order, ignoring case and accents;
  `#42` finds report 42. A search only narrows what you could already see.
  The same search is `--search` on `agnes admin wallet purchases|mandates|notices`,
  `agnes admin wallet access list`, `agnes wallet access list`,
  `agnes issue list|assigned|shared` and `agnes admin issue list`, and `q` on
  the matching MCP tools. See [Agent Wallet](/documentation/agent-wallet).
