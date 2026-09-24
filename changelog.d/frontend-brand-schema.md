### Internal
- **A brand file is now a schema, not a convention.** `app/brand_assets/brand.schema.json`
  (JSON Schema 2020-12) is the single source of truth for what a per-instance brand
  file may contain — colours as `"R G B"` triplets over the brand-registry colour
  vocabulary, a `shell` of `sidebar` or `topnav`, logos restricted to `/static/…`
  or `https://`, and Agnes-only design tokens under `extensions.agnes.tokens`,
  whose keys must be `--ds-*` and whose values cannot close the declaration block.
  Nothing reads it yet; the loader lands separately.
- **The bundled default brand is generated, not hand-written.**
  `scripts/brand_from_tokens.py` projects the `:root[data-theme="paper"]` block of
  `design-tokens.css` onto that schema and writes `app/brand_assets/agnes-paper.json`;
  `--check` fails when the committed file drifts from the stylesheet. No runtime
  behaviour changes — no instance loads a brand file yet.
