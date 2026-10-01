### Changed
- Artifact search (`q` on `/artifacts`, `artifact_list`) now also finds text that appears only in a recorded decision (title, statement, rationale); creating, editing or deleting a decision re-indexes the artifact.
- Listed and fetched comment threads (`GET /api/artifacts/{id}/comments[/{thread}]`, `artifact_comments`, `artifact_comment_get`, `agnes artifact comments`) now carry a `url` deep link on every thread and reply, `null` when the instance has no reader host.
