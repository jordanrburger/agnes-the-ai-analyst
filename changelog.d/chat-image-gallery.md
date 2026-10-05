### Added
- Web chat now shows the images the agent saves to `outputs/` (PNG, JPEG, WebP, GIF) as a thumbnail gallery above the file chips; a click opens the full image in the preview. Thumbnails are downscaled server-side by the new `GET /api/chat/sessions/{chat_id}/files/thumb` and agent instructions now say that saved images are shown automatically.
