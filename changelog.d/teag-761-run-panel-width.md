### Changed

- For everyone on /agents: the agent panel opens at 440px instead of 380px, and a wide table in a run scrolls inside its own box instead of the whole panel. The rest of the run reading changes below (resizable panel, Expand, folded reports, run rows that open in place, the new card top line and the table edge fade) follow the existing `agents_inbox_next` switch (off by default). The fixes for the agents page's chat ship to everyone.

- On /agents the right-hand panel can be dragged wider and opens wider by default. A run's detail has an Expand button that hides the agents list and gives the run about two thirds of the width, so tables in a run's output are readable; Collapse brings the list back. Wide tables scroll inside the run output instead of the whole panel, and a table with columns out of view fades at that edge, in the panel and in chat answers alike.

- On /agents, a run's report lives in the agent's chat. A long report is collapsed there with Show full report, and opens when you jump to it. Clicking a run in the side panel, or Run details on its card, scrolls the chat to the report and opens that run's row in the Runs list with its status, duration, fix actions and transcript, instead of a second copy of the report. Clicking the run again closes it. Runs are grouped by day. The full report still opens in the panel when the chat does not hold that run.

### Fixed

- On /agents, clicking a run in the side panel's Runs list did nothing for the agent's owner since the new chat. It now scrolls the conversation to that run, and when the run is not in the conversation it opens the run's details in the panel.
- On /agents, the Agent panel button in the chat header opens the page's side panel again. It had opened a second panel inside the chat that said the agent wasn't available.
- The chat header's actions (Agent panel, Files, Copy transcript) are icons only at every width; their names stay available to screen readers.
- On /agents, the chat's ⋯ menu offers the agent's actions again: Share…, Edit agent, Change look…, Save as template…, Duplicate and Delete…, each only to the people who may use it, and each opening on the agents page. They had been missing since the new chat.
- On /agents, the chat header shows the agent's status line again (for example "Needs you · Next run tomorrow 7:00 AM"), and a Conversation history icon when you have more than one conversation with the agent.
- Run cards in an agent's chat lead with the run's headline, with the report's own headings set below it. The top line names the schedule and time ("Morning briefing · 7:04 AM", plus "Run now" or a problem word when it matters) and opens that run in the agent panel; the separate Run details button is gone. Show full report sits under the folded report, and a jump to a tinted problem card is marked with a neutral ring.
