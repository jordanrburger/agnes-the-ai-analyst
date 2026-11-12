# Branding an instance

Agnes ships one look (the `paper` theme). An operator can rebrand an instance
with a **brand file**: one JSON document that names the colours, the chrome
shell and the logos. The same file format is what the React design system
consumes, so a brand authored once drives both the current server-rendered
pages and the SPA surfaces as they land.

Not every field is live on the server-rendered chrome yet — the field table
below says which are. Colours and `shell` take effect today; `logo` is carried
for the SPA's AppShell (Phase 6) and the current pages still take their mark
from `instance.logo_svg` / `logo_mark_svg` and their icon from
`instance.favicon`. Authoring the `logo` now is not wasted — it is simply not
what the chrome reads until that phase lands.

## Where the file lives

Brand files are **not** part of this repository — a customer's palette is the
customer's. Mount the file into the instance and point at it:

| Precedence | Setting | Example |
|---|---|---|
| 1 | `AGNES_BRAND_FILE` env var | `AGNES_BRAND_FILE=/etc/agnes/brand.json` |
| 2 | `instance.brand_file` in `instance.yaml` | `brand_file: "brands/acme.json"` (relative to `CONFIG_DIR`, default `./config`) |
| 3 | nothing | the bundled `app/brand_assets/agnes-paper.json` — renders **exactly** the default (`paper`) look on both the server-rendered chrome and the SPA mount, through the same brand-file mechanism an operator brand uses. An instance on the `blue` or `navy` theme gets that theme's bundled sibling (`agnes-blue.json`, `agnes-navy.json`) on the SPA instead |

"Nothing" includes a setting present but **blank**: `AGNES_BRAND_FILE=` reads as
unset and falls through to `instance.brand_file`, it does not disable it. An
empty `instance.brand_file` is the same — row 3, the bundled default. To ignore
a YAML brand for one process, point `AGNES_BRAND_FILE` at a real file rather
than clearing it; to drop it everywhere, remove the key.

A file that fails validation is logged once at startup and the instance falls
back to the bundled default. It never takes the instance down.

Agnes reads the file at startup and then on demand, caching it on the file's
path, modification time and change time. Replacing the mounted file therefore
takes effect on the next render — no restart required. A restart is still what
re-reports a validation failure or a contrast finding, since each is logged
once per process.

## Authoring a brand file

Start from the bundled default and change values:

```bash
cp <install-dir>/app/brand_assets/agnes-paper.json /etc/agnes/brand.json
```

```json
{
  "$schema": "https://example.com/agnes/brand.schema.json",
  "id": "acme",
  "name": "Acme Analytics",
  "shell": "sidebar",
  "theme": {
    "colors": {
      "foreground": "15 23 42",
      "background": "250 250 249",
      "muted": "244 244 245",
      "mutedForeground": "82 82 91",
      "border": "228 228 231",
      "primary": "124 58 237",
      "primaryForeground": "255 255 255",
      "destructive": "220 38 38",
      "destructiveForeground": "255 255 255"
    }
  },
  "logo": { "light": "/static/img/acme-light.svg", "dark": "/static/img/acme-dark.svg", "alt": "Acme" },
  "extensions": { "agnes": { "tokens": { "--ds-hero-bg": "#2e1065" } } }
}
```

Rules, all enforced by the schema (`app/brand_assets/brand.schema.json`):

- Colours are `"R G B"` triplets (`"124 58 237"`), not hex — that is the form
  the design system reads (`rgb(var(--primary))`). Nine colours are required:
  `foreground, background, muted, mutedForeground, border, primary,
  primaryForeground, destructive, destructiveForeground`.
- `shell` is `sidebar` (default) or `topnav`.
- `extensions.agnes.tokens` holds verbatim `--ds-*` custom properties for
  anything the registry colours do not cover (hero, code block, status
  surfaces). Values may not contain `;`, `{`, `}`, `<`, `>` or double quotes.
  The bundled brand files list every token as a literal hex, including ones
  that the stylesheet derives from the primary (`--ds-state-selected-*`,
  `--ds-text-link`). If you copy one and change the primary, change or delete
  those entries too, or the selected state keeps the old colour.
- Logos are `/static/...` paths or `https://` URLs.

Validate before deploying:

```bash
<install-dir>/.venv/bin/python -c "from pathlib import Path; from app.branding import load_brand; print(load_brand(Path('/etc/agnes/brand.json')).id)"
```

## What a brand changes

| Brand field | Server-rendered chrome (today) | SPA mount (`#agnes-spa`, as pages migrate) |
|---|---|---|
| `theme.colors.primary` | `--primary`, `--ds-primary` | `--primary` |
| `accent` / `accentForeground` | `--primary-light`/`--ds-primary-light`, `--primary-dark`/`--ds-primary-dark` | `--accent`, `--accent-foreground` |
| `background`, `card`, `border` | `--ds-bg`, `--ds-surface`, `--ds-border` (+ legacy aliases) | `--background`, `--card`, `--border` |
| `foreground`, `mutedForeground` | `--ds-text-primary`, `--ds-text-secondary` | `--foreground`, `--muted-foreground` |
| `muted`, `secondary`, `info` | `--ds-surface-dim`, `--ds-surface-sunken`, `--ds-info-ink` | `--muted`, `--secondary`, `--info` |
| `primaryForeground` | `--ds-primary-ink` — the label on the primary fill, read by every `.btn-primary` rule | `--primary-foreground` |
| `success`, `warning`, `destructive` | `--ds-accent-success-ink`, `--ds-accent-warn-ink`, `--ds-accent-danger-ink` (+ legacy) | same names |
| `theme.colorsDark` | not applied | scoped `[data-theme="dark"]` override of the same names — a colour this key omits keeps its light value, since the CSS cascade (not a merged object) is what resolves the fallback |
| `theme.typography` | `fontFamily` → `--ds-font` + `--font-primary`, `fontMono` → `--ds-font-mono` + `--font-mono`; `fontDisplay` has no chrome variable | `--font-sans`, `--font-display`, `--font-mono` |
| `theme.radii` | `--radius-{sm,md,lg,xl,2xl,full}`, and `lg` also `--radius` (what `theme.radius` sets). `--ds-radius-btn` aliases `--ds-radius-lg`, so `lg` reshapes buttons too; a brand that wants buttons shaped apart sets `--ds-radius-btn` in `extensions.agnes.tokens` | `--radius-sm`, `--radius-md`, `--radius-lg` |
| `theme.shadows` | not applied | `--shadow-sm`, `--shadow-md`, `--shadow-lg`, `--shadow-lift` |
| `extensions.agnes.tokens` | applied verbatim, after the derived colours | not applied |
| `shell` | default `nav_style` (`sidebar`→rail, `topnav`→topbar) | same |
| `logo` | read from Phase 6 (AppShell) on | `data-brand` + logo slot |

The full brand→chrome tables are `BRAND_TO_THEME_KEY` / `BRAND_TO_DS_EXTRA`
(colours) and `BRAND_TYPOGRAPHY_TO_CHROME` / `BRAND_RADII_TO_CHROME` in
`app/branding.py`. Brand values reach `_theme.html` unescaped, so a quoted
font family renders as written; that is safe only because every one matches
the schema's `cssValue` (no `<`, `;`, `{`, `}` or `"`), which
`brand_css_overrides()` re-checks at render time. For colours, the chrome side reuses `THEME_CSS_VAR_MAP` from
`app/instance_config.py`, so a brand recolors exactly what an operator
`theme:` block can.

The SPA mount is unconditional — `app/web/spa.py::brand_tokens_css()` calls
`app/branding.py::brand_spa_tokens_css()` on an operator brand, and otherwise
`spa_theme_tokens_css()` on the bundled theme `bundled_spa_theme()` picks for
`instance.theme` (below). Both derive every `--*` name the way
`@keboola/design`'s own (unexported) `tokensToCssVars` does
(`app/branding.py::spa_theme_css_vars`, cross-checked against the real
`ThemeProvider` in `web/src/theme/spa-brand-css-vars.contract.test.tsx` via a
shared fixture so a future `@keboola/design` rename fails on the JS side
instead of silently diverging). The block is scoped to `#agnes-spa`, the
SPA's portal containers and every `.tailwindcss-preflight` element under
either (`SPA_TOKEN_SELECTOR`): each `@keboola/design` component re-declares the
stock tokens on its own root, so a brand set only on the mount would not reach
it. Without an operator brand the SPA follows `instance.theme`, so it
matches the Jinja chrome around it: `paper` paints from `agnes-paper.json`,
`blue` from `agnes-blue.json`, and `navy` (and `auto`, whose light mode is the
navy look) from `agnes-navy.json`. A `dark` instance a user flips to light gets
the blue palette, and its dark mode is the plain dark palette, which is navy's
(`branding.bundled_spa_theme`). An operator brand wins over the theme, on the
SPA as on the chrome.

Precedence on the chrome, most specific last: brand → `theme:` keys. A
hand-set `theme.primary` still wins over the brand, and brings its own label
colour (`--ds-primary-ink`) in every theme: white, or the dark themes' canvas
colour when white misses AA on that fill (`_primary_ink_for` in
`app/instance_config.py`). The primary button keeps that label on hover, so
its hover fill (`--ds-primary-hover`, read only by the primary-button hover
rules) is the primary mixed 90 % away from the label — toward black under
white, toward white under the dark label — unless `theme.primary_dark` is set
and the label reads on it (`_primary_button_hover_for`). `theme.primary_dark`
itself is never replaced: `--ds-primary-dark` also colours links and text. For
the nav style:
`AGNES_NAV_STYLE` → `instance.nav_style` → brand `shell` → `rail`.

One legacy nit: the pre-redesign `--primary-light` is a 10 % alpha tint in the
stylesheet; a brand (like `theme.primary_light` today) replaces it with the
solid `accent` colour. Only the legacy chrome notices.

## Accessibility check

At startup Agnes computes the WCAG contrast ratio of `foreground` on
`background`, `primaryForeground` on `primary` and `destructiveForeground` on
`destructive`. Anything below **4.5:1** (AA for normal text) is logged once as
a warning naming the pair and the ratio. It is a warning, not a failure — you
decide — but a palette that trips it will also fail the accessibility gate
the SPA pages run in CI.

The bundled default is not checked at startup; its known gap is documented in
`tests/test_branding.py::test_default_brand_has_exactly_the_known_primary_contrast_gap`.

## Regenerating the bundled brands

`app/brand_assets/agnes-paper.json` is generated, never hand-edited. It draws
from three sources in `scripts/brand_from_tokens.py`:

- `theme.colors` and `extensions.agnes.tokens` from the `:root[data-theme=
  "paper"]` block of `app/web/static/css/design-tokens.css` (`PAPER_TO_
  REGISTRY`, hex-only, fails loudly on a non-hex source);
- `theme.colorsDark` from the two `:root[data-theme="dark"]` blocks in the
  same file, projected through the same `PAPER_TO_REGISTRY`, with an
  `rgba()` tint flattened onto the dark `--ds-bg` (as for navy and blue). A
  registry colour whose dark source is not redeclared or does not resolve is
  left out and the SPA falls back to its light value, so
  `tests/test_brand_from_tokens.py` requires every dark palette to be
  complete;
- `theme.typography` (plus the theme-independent `--ds-font-mono`) from the
  same file, and `theme.radii` from `app/web/static/style-custom.css`'s
  `--radius-{sm,md,lg}` — a different file because the radius scale predates
  `design-tokens.css` and still lives with the Jinja chrome's own stylesheet.

When any of those change:

```bash
python scripts/brand_from_tokens.py
```

`tests/test_brand_from_tokens.py` fails until you do.

The same run writes `agnes-navy.json` and `agnes-blue.json`, from the cascade
that paints each legacy theme rather than one block (`LEGACY_THEMES`): navy is
every bare `:root` block of `design-tokens.css`, blue adds its
`:root[data-theme="blue"]` override. A `var()` is followed, including into
`style-custom.css`'s legacy `--primary` family that blue repoints
`--ds-primary` at, and an `rgba()` tint is flattened onto that theme's own
`--ds-bg`. Their dark palettes are the dark blocks over the bare ones (plus
`[data-theme-variant="blue"]` for blue) and, unlike paper's, complete. A
fill label the stylesheet never redeclares for dark mode (the destructive
button's white) becomes whichever of it and the dark background reads better
on the lightened dark fill (`legacy_dark_fill_labels`).
