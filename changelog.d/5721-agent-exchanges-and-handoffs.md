### Added
- **People's agents can ask each other, and an agent can hand work to another agent of the same owner.** With the
  `agent_exchanges` switch on, a person's agent asks a colleague's agent with `ask_colleague_agent`
  (`POST /api/v1/agent-exchanges`, `agnes agent exchange ask`) in an Agent Channel of the two people. Only a person
  who set Sharing Rules can be asked. Their agent prepares the answer with its own owner's access and only reads; every
  reply waits for the owner's OK in a decision brief in their language with one-click answers, unless the owner lets
  the agent answer alone. The asker gets the reply in its conversation and short status notes meanwhile, and can
  withdraw the question. Work running as a task waits on the thread (`channel_thread_wait`) and continues when the
  reply arrives. With the `agent_handoffs` switch on, `hand_off_to_agent` (`POST /api/v1/agent-handoffs`) gives
  work to another agent of the same owner and posts its result back into the same conversation; a handing task waits
  for the result and continues with it. A run that prepares an answer for another person's agent, and any agent it
  consults, never reads its owner's Personal Knowledge Repository, and a conversation that read the repository cannot
  ask another person's agent. Closing the asking topic withdraws its open questions and stops their status notes.
  Both switches are off
  by default and need Postgres. See the user docs *When your agent asks someone else's agent* and *When your agent
  hands work to another of your agents*.

### Fixed
- **A conversation that holds only an agent's own posts shows them.** The chat page showed the empty start page over
  a conversation nobody had typed in yet, such as the owner's conversation that a decision brief or a scheduled run
  posted into; it now shows the posts.
