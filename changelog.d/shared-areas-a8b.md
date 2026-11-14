### Added
- **See what you share and who read it, and stop a share at once.** Behind the `knowledge_repository_sharing`
  switch, the owner of a Personal Knowledge Repository can list their Shared Areas with the people, groups (and
  their current members) and note counts (`agnes knowledge-repo shares`, `my_shares`,
  `GET /api/v1/me/knowledge-repository/shares`), see who was shown which note, when and where, as a full read or
  a search snippet, never the search text (`agnes knowledge-repo share-reads`, `my_share_reads`), and stop a share
  for everyone or one person from the web page, the CLI (`agnes knowledge-repo shares stop`) or `my_share_stop`.
  A stop takes effect at the next read, before any sync, and stays in force until the owner shares again from
  their vault; Agnes never widens a share. On a vault that syncs `scout-config.yaml`, Agnes also writes the
  narrowing into its privacy settings in a commit of its own. `agnes knowledge-repo status` now shows how many
  Agnes commits wait to be pulled. The new page is at `/me/knowledge-repository`.
  See [Your Personal Knowledge Repository](/documentation/personal-knowledge-repository).
