### Added
- **Comments and decisions can be about a page.** A comment or decision names the page of an artifact
  (`page_id`, or `--page` in `agnes artifact comment`, `comments` and `decision add|update`, and the
  matching `artifact_comment*` / `artifact_decision_*` MCP arguments) and, for a comment, a revision of
  that page; omitted still means the home page, and a decision with neither a page nor a revision stays
  about the whole artifact. Lists and counts show one page at a time. Page comments and decisions travel
  with an artifact export and import, and need the knowledge-spaces switch. Deploy with writers stopped:
  the release carries a migration, and downgrading it is refused while page comments or page decisions
  exist.
