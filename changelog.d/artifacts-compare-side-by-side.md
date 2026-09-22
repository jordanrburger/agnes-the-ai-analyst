### Changed
- **Artifacts: side by side inside the compare modal.** The *Side by side* tab of the artifact detail page's comparison now renders both picked versions next to each other in place, instead of linking out. Each is a sandboxed frame of a new read-only reader-host route, `GET /p/{share_id}/v/{number}/embed`: same access as the version view, no reader menu, no live data, and the only reader route the main Agnes origin may frame (its `frame-ancestors` names exactly that origin; every other reader route stays unframable). A browser without a reader-host session sees a hint to open the artifact once to sign in, rather than two empty frames.

### Fixed
- **Detail pages in Dark mode.** On an instance using the default paper theme, a user who switched to Dark saw the side panel's section icons blown up to the full column width on every resource detail page (artifacts, data packages, tables, plugins, and the rest). They now stay icon-sized in every theme.
