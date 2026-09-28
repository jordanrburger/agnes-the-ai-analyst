### Fixed

- The rail's brand mark and lockup are now sized when the configured `instance.logo_mark_svg` / `instance.logo_svg` is an `<img>` (for example a base64 `data:` URI) rather than an inline `<svg>`. Previously the image rendered at its own size and the collapsed rail showed only a cropped corner of it.
