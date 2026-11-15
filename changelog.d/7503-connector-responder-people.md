### Added
- **An Issue Connector can be told who works each report.** With `shares_people` on
  (`agnes admin issue connector create|update --shares-people`, off by default), every group
  responder served to that connector carries `people` (name and email of the group's members who
  may see the report, without the reporter when someone else is left, at most 20) and
  `people_more`, read from the group when served. Behind `issue_connectors`. See
  `docs/api-reference.md` (Issue connector API).
