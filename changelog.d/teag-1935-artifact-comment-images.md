### Added
- **Images in artifact comments.** A signed-in person who may comment can paste,
  drop or pick a PNG, JPEG, GIF or WebP image in a comment on the artifact page,
  and in a comment or reply on the review page. Everyone who can see the comment sees
  the image, nobody else can open it, and deleting the comment removes it. The
  editor's comments panel now shows comments formatted. Needs
  `artifact_knowledge_spaces`; images are capped by
  `artifacts.limits.max_comment_image_bytes` (default 10 MiB). New routes
  `POST /api/artifacts/{id}/comment-images` and
  `GET /api/artifacts/{id}/comments/{thread_id}/images/{sha256}`, with reader-host
  twins; migration `0546_artifact_comment_asset_refs`.
