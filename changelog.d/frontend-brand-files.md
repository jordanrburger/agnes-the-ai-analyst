### Added
- **Brand files.** An operator can rebrand an instance with one JSON brand file
  (`AGNES_BRAND_FILE` env or `instance.brand_file`; schema in
  `config/schemas/brand.schema.json`) that recolors the chrome and supplies the
  default nav style from its `shell`. Explicit `theme:` keys and `nav_style`
  still win; with no brand file configured nothing changes. A palette below
  WCAG AA 4.5:1 is logged once at startup. See `docs/branding.md`.
