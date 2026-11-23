### Changed
- **Artifact cards in the grid and on a space's home load their pictures
  faster and reloads download no images.** Each stored cover (uploaded or
  extracted) gets small WebP copies (`render.previews.sizes`, default 480 and
  240 px); a page of up to 50 cards loads them in one bundle from
  `GET /api/artifacts/thumbs`, shows a blurred preview first, and a reload
  revalidates the bundle with `304`. List rows and space index items carry
  `thumb`; older artifacts get their copies from the background job
  `artifact-thumbs-fill`. Under the `artifact_static_previews` switch. See
  `docs/artifacts.md` → Cover images and link previews.
