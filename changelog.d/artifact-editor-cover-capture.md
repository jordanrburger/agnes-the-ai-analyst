### Added
- **Artifacts published from the web editor get a cover image.** When you press Publish, the editor takes a picture of the top of your document (page width, fonts and settings as you see them, the first slide in Slides mode) and uses it as that version's cover, unless the document names its own `og:image` or you uploaded a cover. The picture is skipped without stopping the publish when the document starts with an HTML or diagram block, an assistant suggestion is open or capturing takes longer than a few seconds. Needs `artifact_web_editor`. See `docs/artifacts.md` (Cover images and link previews).

### Internal
- `POST /api/artifacts/working-copies/{id}/publish` accepts an optional `snapshot_cover`; the web build gains the lazily loaded `modern-screenshot` dependency.
