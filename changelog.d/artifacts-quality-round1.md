### Added
- `GET /api/artifacts/{artifact_id}/export/markdown` downloads a live version as
  Markdown from the app, so the viewer's "Download Markdown" no longer stops on
  a reader-host sign-in page.

### Fixed
- In dark mode, HTML artifacts that do not declare their own dark styling are
  shown on a light page instead of dark text on a dark background.
- Opening an artifact you cannot see now says "You can't open this artifact"
  and offers "Request access" instead of a generic "doesn't exist" page.
- Artifact search ignores accents: "trzeb" finds "tržeb" in titles, owners,
  summaries, keywords and your tags, and in Apps listed with artifacts.
- Artifact access reads the same everywhere: "People and groups" replaces
  "Selected" in the list and its filters, and the viewer no longer shows a bare
  "Groups" chip for an artifact shared only with people.
- Artifact cards show "Final" and no longer mark every artifact as "Draft".
