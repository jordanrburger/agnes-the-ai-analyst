### Fixed
- **The check before a Library upload no longer reports a missing description
  for a bundle that carries it in its own files.** `POST /api/store/entities/dryrun`
  judged only the description typed into the form, so a skill, agent or plugin
  whose description sits in `SKILL.md` front matter or the manifest came back
  with `description: empty` and `would_publish: false`, although the upload
  itself accepted it. The dry-run now falls back to the bundle's description
  exactly as the upload does.
