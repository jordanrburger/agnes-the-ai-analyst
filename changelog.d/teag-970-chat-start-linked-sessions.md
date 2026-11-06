### Fixed
- **Starting a chat no longer freezes the whole instance for seconds.** Every
  chat start walked the user's agent conversations from the last day and
  resolved each agent's full authority only to read one yes/no answer, on the
  request loop, so every page and API call waited behind it. Only
  conversations with an open turn are checked now, and the answer comes from
  the agent row alone. A passthrough conversation with the user's own agent is
  now also recognized as sharing the user's workspace rules, which the old
  check never did.
