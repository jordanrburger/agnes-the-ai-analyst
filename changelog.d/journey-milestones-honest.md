### Fixed

- **The onboarding checklist can be finished.** It was six steps ending in
  "Create your first agent" — something most analysts never do — so it read
  "5 of 6" forever and the only way out was to give up. It is three steps now:
  ask a question, put knowledge in your stack, take Agnes to your tools. The
  retired milestones are still recorded, just no longer counted.
- **Skipping onboarding no longer records it as completed.** "Skip" wrote every
  milestone as done, so a dismissal and a real completion were the same record
  in the table every adoption figure is read from. It hides the card now and
  leaves your progress alone — the same way the admin setup checklist has always
  worked.
- **"Ask your first question" now ticks wherever you ask it.** The milestone was
  written only by the web chat, so a question asked from Slack, the CLI, MCP or
  the agent API left the checklist telling you to ask your first question
  forever. It is recorded where the message is saved, on every path.
- **Following one step no longer completes another.** Three of the six steps
  pointed at the Library, and simply arriving there ticked "Explore your
  Library" — so opening one row silently completed the one above it. No two
  remaining steps share a destination.
