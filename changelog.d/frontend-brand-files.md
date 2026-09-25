### Added
- **Brand files.** An operator can rebrand an instance with one JSON brand file
  (`AGNES_BRAND_FILE` env or `instance.brand_file`; schema in
  `app/brand_assets/brand.schema.json`) that recolors the chrome and supplies the
  default nav style from its `shell`. Explicit `theme:` keys and `nav_style`
  still win; with no brand file configured nothing changes. A palette below
  WCAG AA 4.5:1 is logged once at startup. See `docs/branding.md`.
- The brand file is resolved at startup, so a file that fails the schema — or a
  palette below WCAG AA — reports itself in the restart's log rather than
  waiting for the first themed page view, which on a quiet instance could be a
  long wait or never. That read warms the cache rather than freezing the answer:
  the brand is cached on the file's path, mtime and ctime, so replacing a
  mounted brand file takes effect on the next render without a restart. What a
  restart still buys is the reporting — a validation failure and a contrast
  finding are each logged once per process.
- The settings panel renders the nav style actually in force rather than the
  registry's static `rail`. Saving any instance setting posts every rendered
  leaf, so under a `topnav` brand with no explicit override the first save used
  to persist `rail` and silently retire the brand's own navigation.

### Changed
- `--ds-primary-ink` is the label colour on `--ds-primary`. It is `#ffffff` in
  every theme shipped here — which is why `.btn-primary` hardcoded white in four
  rules across two stylesheets — and it is what a brand's `primaryForeground`
  now sets, so a brand with a light primary gets a readable CTA instead of white
  on near-white.
