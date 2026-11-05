### Fixed
- **The admin session transcript shows its turn timeline and span waterfall again, and opens JSON and CSV tool payloads as a tree and a table.**
  A strip of turns sized by wall time (failed turns in red) opens a turn; each turn starts with its
  spans (prompt, replies, tool calls), and clicking one jumps to that event. A JSON payload opens as a
  folding tree and a comma- or tab-separated payload as a table, with Pretty and Raw still a click away.
  Restores what the Jinja page had before the React port (TEAG-1202).
