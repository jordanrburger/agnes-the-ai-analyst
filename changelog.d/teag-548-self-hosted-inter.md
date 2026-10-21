### Fixed
- **Pages no longer load the Inter font from Google Fonts or `ui.keboola-assets.com`.**
  The sign-in pages and every signed-in page now use the Inter copy the
  instance already ships, so a browser contacts no outside font host. The
  on-prem egress list (`docs/on-prem-deployment.md`, Appendix A) drops the
  Google Fonts row for pages and names the Gravatar avatar requests on the
  People and Adoption admin pages. (TEAG-548)
