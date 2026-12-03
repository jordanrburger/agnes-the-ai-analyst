### Fixed
- **`agnes admin cards report` now shows which client answered an approval
  that was waiting after its turn ended.** Answers to such approvals, and the
  same answers forwarded between servers, were counted as answered from
  `unknown`; they now carry iPhone, macOS, web or the command line like every
  other answer. Only the answer that reached the agent is counted; a failed or
  losing attempt never sets the client.
