### Fixed
- The **Add a participant** picker on an issue report finds people again on
  instances with artifacts off. It searches through the new
  `GET /api/issues/{issue_id}/participant-search`, open to who may add people
  to the report, instead of the artifacts people search, and says when the
  search failed instead of "Nobody matches".
