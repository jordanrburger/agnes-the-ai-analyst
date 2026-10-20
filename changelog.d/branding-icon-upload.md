### Added
- **Admins upload the browser tab icon and the square logo mark as files in
  Instance settings, so neither has to be hosted somewhere first.** The tab icon
  takes a PNG, ICO or SVG file up to 50 KB and still takes a web address, the
  mark a PNG or SVG file up to 100 KB, both show in the brand preview, and the
  instance keeps them in its settings, so they survive restarts and settings
  exports. A save that sets the tab icon to an embedded file that is not an
  image, or one over 50 KB, answers 422, from the editor, Import and
  `agnes admin config apply` alike.
