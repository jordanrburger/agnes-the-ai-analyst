### Added
- **Issue Connectors resolve a report in a responder's name.** With the `issue_connectors` switch on,
  `POST /api/issue-connector/v1/resolve` resolves the report linked to a thread when the person named matches a user
  here who responds to it; the resolve and its audit row name that person. Anyone else is refused, and a report the
  support tracker holds is refused as `externally_managed` (#7448).
