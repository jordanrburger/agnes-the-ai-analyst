### Changed
- **Opening an artifact link makes fewer database and storage round trips.** The page shell asks for the same
  grants, people and waiting decisions once per request, and the document frame reuses the version it has just
  authorised. What each reader may see is unchanged.
