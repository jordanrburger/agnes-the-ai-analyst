### Internal
- **`app/branding.py` resolves, validates and caches an operator brand file.**
  Precedence is `AGNES_BRAND_FILE` > `instance.brand_file` (resolved against
  `CONFIG_DIR`, like `instance.yaml`) > the bundled `config/brands/agnes-paper.json`.
  A brand that fails the schema is logged once and falls back to the bundled
  default — a typo in a brand file can never take an instance down — and that
  fallback deliberately does not count as an operator brand, so it emits nothing.
  Parsed brands are cached on `(path, mtime)`.
- **The loader derives what each surface needs from one brand.** `--ds-*` and
  legacy `--*` overrides for the Jinja chrome (routed through the existing
  `THEME_CSS_VAR_MAP` so a brand recolors exactly the pairs an operator `theme:`
  block would, with `extensions.agnes.tokens` overlaid verbatim on top), scoped
  `"R G B"` custom properties for a future SPA mount, the nav style implied by
  `shell`, and WCAG AA contrast findings that warn and never fail. The bundled
  default is proven to be an identity over the paper theme by
  `test_default_brand_is_identity_over_paper_tokens`.
- Nothing calls the loader yet — `get_theme_css_overrides()` and `get_nav_style()`
  are wired up in a following change, so no instance renders differently.
