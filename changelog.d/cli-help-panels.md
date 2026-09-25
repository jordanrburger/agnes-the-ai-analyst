### Changed
- **`agnes --help` now groups its ~50 top-level commands into named panels**
  (Getting Started, Data & Queries, Semantics & Knowledge, Agents & Tools,
  Library & Stack, Publishing & Apps, Workspace Internals, Support, Admin)
  instead of one flat list.
- `agnes onboard`'s summary now mentions `agnes --install-completion` for
  shell tab completion.

### Fixed
- `agnes skills list` no longer reports `---` as the description for skills
  whose markdown starts with YAML frontmatter (`agnes-data-querying`,
  `agnes-table-registration`) — it now reads the frontmatter's
  `description:` field.
