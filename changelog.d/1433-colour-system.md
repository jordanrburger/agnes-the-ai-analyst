### Fixed
- **Colours that pages read but were never defined now exist,** so the
  mention panel's error text and the missing-page message render red, the lint
  warning chip renders amber, and the setup count in the sidebar uses the
  stronger text colour it was written for.

### Internal
- **A colour role layer for new UI.** `colour-roles.css` names what a colour
  is for (action, accent, AI, status, kind family, chart) and points each role
  at today's colours, so nothing changes on screen. It loads wherever the
  app's tokens load: the app, signed-out pages, the Space map and Storybook.
  About 160 hard-coded colours in components and the artifact reader now read
  roles or a single token block. App charts get `--ds-chart-1…8` in the tones
  people and agents already use. Guards in `tests/test_colour_system.py`: every
  `--ds-*` read is defined, every page that loads the tokens loads the roles,
  hard-coded colours never grow, only roles read the generated OKLCH scales
  (`scripts/generate_colour_scales.py`), and the contrast test checks the role
  pairs, listing today's three known gaps.
