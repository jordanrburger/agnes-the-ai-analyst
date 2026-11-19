### Changed
- **People opens on the reporting lines.** Opening People now shows who reports
  to whom as the tree of cards first, with the Reporting lines, People and Units
  tabs; the list of everyone, with its search and views, moved to the People tab
  at `/people/list`. Links to `/people/reporting-lines` and to the list's old
  address keep working.
- **Reporting lines open at once, for a company of any size.** The tree comes
  from the server a branch at a time: it opens on the top of the company and
  your own line (the people above you, your colleagues and your reports, the
  path to your card drawn in colour), a closed card says how many sit under it,
  opening a card loads its people, a large top of the company comes fifty cards
  at a time, and **Find a person** opens anyone's line, with Back returning to
  where you were. The tree holds the people in the directory; one line under it
  counts the people who have an account but are not in the directory, someone
  outside the directory sees it open from the top with a sentence saying so, and
  an empty directory shows what an admin does next. The tree is one Tab stop and
  the arrow keys move through it. Nobody is left out above 2,000 people any
  more, and **Expand all** is gone. `GET /api/directory/reporting-lines` (with
  `roots_total`, `roots_offset` and `outside_directory_count`), `agnes directory
  reporting-lines`, MCP `directory_reporting_lines`.
