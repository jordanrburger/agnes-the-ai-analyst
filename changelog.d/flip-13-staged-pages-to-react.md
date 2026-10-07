### Changed
- **Thirteen admin and personal pages are now React only.** `/admin/studio`,
  `/admin/studio/suggestions`, `/admin/issues`, `/me/issues`, `/admin/store`,
  `/admin/tokens`, `/agents/schedules`, `/artifacts/design-systems`,
  `/admin/sync`, `/admin/marketplaces`, `/admin/database`, `/me/memory-mining`
  and `/admin/semantic-sources` are served by the React shell, and their
  server-rendered twins and the `/_legacy` copies of them are gone.
- `GET /api/admin/issues` carries a `mirror_gap` list naming the categories the
  external tracker does not mirror, so the admin queue can show the notice the
  server-rendered page used to build itself.

### Fixed
- **The React admin issue queue is complete.** An admin can open a report in a
  side panel, reply to the reporter, resolve it with a note and clear its
  external tracker link, all of which previously only worked on the
  server-rendered page.
- **The React marketplaces page warns about plugins no group can see.** The strip
  listing ungranted plugins, with a link to grant them, was missing from the
  React head.
- **Report comments keep their attachments in the React side panel.** A reporter
  or admin can attach files to a comment (up to five, a file-only comment is
  allowed, paste a screenshot works too), see the files already sent with a
  comment, and delete an unsent one. Files support removed show as removed.
