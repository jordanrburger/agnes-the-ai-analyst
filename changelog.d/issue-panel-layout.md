### Fixed
- **The issue report panel is a side panel again, not a full-screen sheet.** On
  My reports and Issue reports, a long description, link or browser string
  stretched the panel across the whole window, and on a phone past its edge.
  Every side panel now opens 600px wide (capped at the window), the artifact
  details panel included, and long links and browser strings wrap inside it.
- **A report's thread reads as a conversation again.** The reporter's comments
  sit on the left and every answer on the right, each in its own card, with
  support's replies tinted, on both pages.
- **My reports picks up new replies while a report is open.** The open report
  refreshes every 10 seconds while the tab is visible, as Issue reports already
  did, and a refresh leaves an unsent comment and its files alone. A refresh
  that fails on either page keeps the report on screen instead of replacing it
  with an error.
