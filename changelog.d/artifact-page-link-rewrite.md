### Added
- **Page links work in an exported artifact.** In the ZIP reading files, links to other
  Pages now point at the sibling files, so they open in Obsidian; links to trashed or
  unknown Pages stay as written and the README lists them. The reader's Markdown export
  turns page links into reader links, and agents that read an artifact get a `links` list
  next to the unchanged text. The kept versions and `/raw` are not changed. A ZIP exported
  with the switch on cannot be imported by an older release (`link_rewrite: projections`).
- **Comments and decisions in the export.** The ZIP reading files now include `Comments.md` (comments and replies by page and revision) and `Decisions.md` (the decision register) when there is something to list.
