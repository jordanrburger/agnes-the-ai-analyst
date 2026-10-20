### Changed
- **Every page now shares one content width.** Pages cap at 1400px and centre
  on large screens; before, app pages stopped at 1280px, list and admin pages
  at 1400px, and the Library had no cap at all and stretched edge to edge.
  Pages with a docked details panel (Library, Artifacts) keep the list at the
  same width with the panel beside it. Chat and the split views (Agents,
  Inbox) stay full width.

### Internal
- `--width-page` (1400px) in `style-custom.css` is the single page measure;
  `--width-app` and `--width-wide` alias it. Two `.container:has(...)`
  overrides are gone, the decision is recorded as D48, and
  `tests/test_page_width.py` guards the shells and the global stylesheets.
