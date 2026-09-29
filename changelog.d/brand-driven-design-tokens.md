### Changed
- **The React SPA now always renders the effective brand's full theme, not
  just colours.** `theme.colors`, `theme.colorsDark`, `theme.typography`,
  `theme.radii` and `theme.shadows` from the resolved brand file (an operator
  brand, or the bundled default) drive `@keboola/design`'s own CSS custom
  properties on the SPA mount, scoped so they never leak into the Jinja
  chrome. Previously only colours were passed through, and only for an
  operator-supplied brand; the bundled default rendered no SPA overrides at
  all. The bundled default (`app/brand_assets/agnes-paper.json`) now also
  carries a dark palette, typography and shape tokens, generated
  deterministically from the same `paper` stylesheet blocks as its colours
  (`scripts/brand_from_tokens.py`).
- **An operator brand's typography and radii now reach the server-rendered
  pages too.** `theme.typography.fontFamily`/`fontMono` and `theme.radii`
  set the chrome's font and radius variables, where before only colours
  applied. A quoted font family (`'Inter', sans-serif`) — in `typography` or
  in `extensions.agnes.tokens` — now renders as written instead of being
  HTML-escaped into an invalid declaration. The bundled default brand is
  unaffected.

### Fixed
- **Primary buttons are readable in dark mode.** The dark themes lighten the
  primary fill for contrast on dark surfaces, but its label stayed white at
  about 2:1; it now uses the dark canvas colour (over 4.5:1) in every dark
  variant. An operator `theme.primary` sets its own label in every theme:
  white, as before, unless white misses 4.5:1 on that colour. The primary
  button's hover follows the operator colour too, so the label stays
  readable on hover; a `theme.primary_dark` the label reads on is kept as the
  hover, and links and text that use `theme.primary_dark` are unchanged.
- **A brand now reaches the React design system's own components**, not
  only the page around them: each component re-declared the stock colours and
  fonts on its own root, so it kept the default look inside a branded page.
- **React pages on the `blue` and `navy` themes now use that theme's
  colours**, not the default `paper` palette, in light and dark mode. Two new
  bundled brands (`app/brand_assets/agnes-blue.json`, `agnes-navy.json`) are
  generated from the same stylesheet blocks as those themes' server-rendered
  pages; an operator brand still takes precedence.
- **Primary actions on detail pages keep a readable label** on a light
  operator primary colour, including on hover.

### Internal
- A new cross-language contract test
  (`web/src/theme/spa-brand-css-vars.contract.test.tsx`) mounts the real
  `@keboola/design` `ThemeProvider` against a shared fixture and asserts it
  against the same values `app/branding.py::spa_theme_css_vars` computes, so a
  future `@keboola/design` upgrade that renames or drops a token fails on the
  JS side rather than silently diverging from the Python mirror.
