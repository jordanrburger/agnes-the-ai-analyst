### Added
- **Read the notes colleagues share with you.** Behind the new `knowledge_repository_sharing` switch (off by
  default, needs `knowledge_repository`), a person can list, search and read the notes other people open to them
  from their Personal Knowledge Repositories: `agnes knowledge-repo shared [search|read]`, the
  `shared_with_me`, `shared_knowledge_search` and `shared_knowledge_read` tools, and
  `GET /api/v1/me/shared-knowledge`. Only a named person, or a member of a group the reader and the owner both
  belong to right now, reads a note; the admin role grants nothing. Inside chat this works only in a conversation
  that is the reader's alone, which the first shared read makes private. Links to notes the reader cannot see show
  their text, not their path. Every read and search hit is recorded for the owner, never the search text.
  See [Notes shared with you](/documentation/shared-with-me).

### Changed
- **Suggesting a repository note for organisation review now follows the note's effective sharing scope.** It
  needs sharing turned on in the vault and a folder that may be shared that widely, not only
  `federation_scope: org` in the front matter.

### Fixed
- **A note with a front matter value YAML cannot build no longer breaks indexing or reading a repository.** A note
  with an impossible date or a tag such as `!!bool foo` is now labelled private, as Scout labels it.
