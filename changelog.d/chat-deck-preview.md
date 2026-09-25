### Added
- Chat: a PowerPoint deck the agent writes now opens in a side pane showing the rendered slides — page through them with the arrows or thumbnails, download the deck, or fall back to the slide text. Deck chips on an answer gain a **Preview** action. **Enlarge** (or a double click on the slide) spreads the pane over the whole window, with **Full screen** on top where the browser allows it; Esc steps back. Rendering uses the server's LibreOffice and is cached per file content.

### Fixed
- Chat file previews and downloads that fall back to the saved copy of a deliverable now use the newest copy, not the first one saved under that name.

### Internal
- Web frontend: widget islands (ADR-FE-7) — a React widget can mount into a page that is still Jinja as a second input of the one Vite build (`spa_island_tags`, registry `app/web/spa.py::ISLAND_ENTRIES`).
- Server image: the web bundle (`web/`) is now built in a `node:22-alpine` stage and copied into the final image. It was gitignored and dockerignored with no build step, so a page's React island never loaded on a deployed instance.
- Server image: metric-compatible Office fonts (Carlito, Caladea, DejaVu) so LibreOffice renders keep their layout.
