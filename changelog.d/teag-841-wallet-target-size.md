### Fixed
- **Small links and buttons on the wallet pages are easier to hit.** The
  external-link icon next to a merchant on `/wallet/merchants`, a mandate's
  task link on `/wallet/mandates` (its clipped second line no longer reaches
  into the next row), and the "Signed, not settled" toggle and "View signed
  purchases" link on `/wallet` now meet the 24 px pointer-target minimum.

### Internal
- Focus rings that repeated the primary colour as a literal (settings links,
  composer buttons, starter prompts, fact-strip hints, code blocks, notice
  and toast close buttons, the theme toggle, stack cards, admin modal inputs
  and the artifact editor's preview mark) now read `--ds-focus-outline`, so a
  change to the token reaches them.
