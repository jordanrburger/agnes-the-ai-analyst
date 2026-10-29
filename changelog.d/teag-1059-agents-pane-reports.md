### Fixed
- **The conversation on the Agents page opens without a 6-second "Opening the
  conversation" wait.** The chat in the pane tells the Agents page again when
  its header shows, when the transcript has painted (so a `/agents?open=` link
  shows the list at once) and which conversation it shows, including a new chat
  and going back to the current one. A conversation the pane reports before the
  agents list has loaded is no longer lost.
- **"Show run" on a topic opens the agent's main conversation first** and then
  highlights the run there, instead of jumping straight to the run details.
