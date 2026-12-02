### Changed
- **An agent's problems read in plain, short words.** A scheduled run that
  could not use a tool because nobody was there to approve it now says
  "Ranní briefing couldn't use Linear's whoami tool", with "It needed your
  approval and nobody was there" and an **Allow whoami** button, instead of a
  raw tool id, "auto-denied" and "Allow the tool it needed". Such a run no
  longer reads "Failed". Other run problems keep the reason and the button
  apart ("The model was busy", **Try again**), a run that never started says
  so, and the Inbox notification uses the same words.
