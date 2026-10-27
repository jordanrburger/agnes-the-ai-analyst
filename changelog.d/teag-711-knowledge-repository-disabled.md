### Fixed
- **With Personal Knowledge Repositories turned off, Agnes now says so instead of
  telling you that you have none.** Every route under `/api/me/knowledge-repository`
  (`agnes knowledge-repo status`, `create`, `delete`, `local-only`, `lease`,
  `search`, `read`, `links`) answers `404 knowledge_repository_disabled`
  "Personal Knowledge Repositories are not turned on on this instance
  (knowledge_repository switch)" while the `knowledge_repository` switch is off,
  instead of `404 knowledge_repository_not_found` "You have no Personal Knowledge
  Repository", which pointed people, admins included, at creating one.
