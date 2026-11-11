### Changed
- **People opens on the reporting lines.** Opening People now shows who reports
  to whom as the tree of cards first, with the Reporting lines, People and Units
  tabs; the list of everyone, with its search and views, moved to the People tab
  at `/people/list`. Links to `/people/reporting-lines` and to the list's old
  address keep working.
- **Reporting lines open at once, for a company of any size.** The tree comes
  from the server a branch at a time: it opens on the top of the company and
  your own line (the people above you, your colleagues and your reports), a
  closed card says how many sit under it, opening a card loads its people, and
  **Find someone in the reporting lines** opens anyone's line. The arrow keys
  move through the tree. Nobody is left out above 2,000 people any more, and
  **Expand all** is gone. `GET /api/directory/reporting-lines`, `agnes
  directory reporting-lines`, MCP `directory_reporting_lines`.
