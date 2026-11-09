### Added
- **A compact panel beside an agent's chat.** With the `compact_agent_panel`
  switch on, the Agents page shows a narrower panel of small cards next to
  the agent's chat, in place of the tabbed panel. A card appears only once it
  has something in it: what the agent works with (with how many connections
  need you to sign in again), its recent activity (a run opens its details
  in the panel), work handed off and in progress, outputs, its schedule, its
  spending mandate and what it has spent, and an About card, open from the
  start, where its name, what it does, its instructions and what it asks
  you before save as you leave the field, with Undo, and show changes made
  from the chat right away. Each card
  collapses and stays as you left it; hide the panel and it stays hidden.
  `GET /api/v1/wallet/mandates?usage=true` adds what each of your own
  spending mandates has spent. Off by default.
