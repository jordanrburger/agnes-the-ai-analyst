### Fixed
- **Pages no longer load the Inter font from Google Fonts or `ui.keboola-assets.com`.**
  The sign-in pages and every signed-in page now use the Inter copy the
  instance already ships, so the app's own pages contact no outside font host.
  An artifact whose design system links a font stylesheet still does, as
  before (`artifacts.design_systems.font_hosts`). The on-prem egress list
  (`docs/on-prem-deployment.md`, Appendix A) drops the Google Fonts row for
  pages and documents Gravatar as an external browser dependency: which pages
  request avatars from `secure.gravatar.com`, that each request carries a hash
  of the person's email, and what blocking the host changes. (TEAG-548)
- **"See people" on a group share request works on the Access page.** On
  `/admin/access` the review panel crashed when an admin expanded the group's
  members, because the members list read the SPA router, which that page does
  not have; it now gets its API client from the panel. (TEAG-548)
