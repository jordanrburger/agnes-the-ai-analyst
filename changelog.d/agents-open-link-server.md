### Changed
- Opening an agent from the agents list is faster: the agents index no longer runs one permission query per tool per shared agent, and the embedded chat page skips setup-card and other-agent lookups it never shows. Admins also get Server-Timing spans on the chat page for measuring.
