### Added
- **Agent work can stay in the main chat.** With the `inline_agent_output`
  switch on, one progress line names the step the agent is on ("Querying
  orders…") and replaces itself, and finished steps fold into one summary line
  ("Queried data 3 times · 2 more steps") instead of an expandable step list
  with "Ran a command". On the Agents page the side panel starts closed and
  drops its Runs tab; run details show in the chat, and run history stays on
  the agent's schedules and in admin. Off by default.
