### Changed
- **Inbox sharing notifications open a short outcome view in the side
  pane** instead of a page: "Shared with you" says who shared the agent and
  through which group, approved, changed and declined shares say what changed
  and what you can do, and an artifact shared with you shows its cover and
  what you can do with it. A full app screen never loads inside the Inbox
  pane.
- **The Share dialog** says "Saving shares it and marks it ready." on a draft
  agent, shows groups an admin added as locked, keeps "Got it" on a declined
  group until you save, and counts Everyone apart from groups.

### Internal
- The new Agents page is built in React and staged behind the current one
  (`web/pages/agents.json` state `staged`): agents beside the open one, views
  All, Needs you, Scheduled and Templates, the agent's conversation with run
  cards and a side panel (Runs, Files, About), the New agent gallery and
  template management. `/agents` keeps serving the current page until a later
  PR turns it on; the current page is also served at `/_legacy/agents`.
- Islands `agent-avatar`, `agent-conversation` and `run-cards` are registered
  for the server-rendered pages that will use them.
