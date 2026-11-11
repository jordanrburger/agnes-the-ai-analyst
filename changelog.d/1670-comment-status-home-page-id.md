### Fixed
- **Changing a comment's status answers in the same shape as the comment list.**
  `PATCH /api/artifacts/{id}/comments/{thread_id}`, `agnes artifact comment-status`
  and the `artifact_comment_status` MCP tool now report `page_id` `home` for a
  comment on the home page instead of an internal page id, and carry the
  author's name, so the CLI no longer prints `page ap_…` or credits "a reader".
