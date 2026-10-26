### Added
- **The browser editor helps when a newer version exists.** If someone, an agent or the CLI published a newer version of the artifact you are editing (or the version you started from was deleted), the editor now shows what differs, as a visual comparison and as Markdown, and lets you switch to the new version, take parts of it change by change, or publish yours on top. Your working copy is never stuck behind a newer version.
- **Limits on working copies.** `artifacts.limits.max_working_copies_per_user` (default 100) and `artifacts.limits.max_working_copy_bytes` (default 30 MiB) cap what one person can keep in the editor; both are editable in `/admin/server-config`.

### Fixed
- **A malformed or very deep Markdown header can no longer fail a save or a publish.** The header that turns a document into slides is size-capped, and a parse failure now means "not slides" instead of an error.
- **Autosave in the browser editor moves less data.** Saving no longer sends the document text back, and a save request over the working-copy size limit is refused before it is read.
