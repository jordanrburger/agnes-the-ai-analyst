### Fixed
- **A per-reader report with certified CRM inputs opens faster after the server was idle.**
  Checking each input's arguments against its tool schema is now remembered for a day
  instead of ten minutes, and the checks one open still needs run side by side on
  the bounded checker instead of one after another.
