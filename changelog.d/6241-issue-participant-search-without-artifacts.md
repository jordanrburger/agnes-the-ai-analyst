### Fixed
- The **Add a participant** picker on an issue report finds people again on
  instances with artifacts off. It searches through the new
  `GET /api/issues/{issue_id}/participant-search`, open to who may add people
  to the report, instead of the artifacts people search, and leaves out the
  reporter and people who cannot see the report.
- A person picker whose search fails now says so instead of "Nobody matches",
  and still offers to add or invite a typed email address.
