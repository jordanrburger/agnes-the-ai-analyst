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
| 3 | nothing | the bundled `app/brand_assets/agnes-paper.json` — renders **exactly** the default look; it emits no overrides at all |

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
| `extensions.agnes.tokens` | applied verbatim, after the derived colours | not applied |
| `shell` | default `nav_style` (`sidebar`→rail, `topnav`→topbar) | same |
| `logo` | read from Phase 6 (AppShell) on | `data-brand` + logo slot |

The full colour→variable table is `BRAND_TO_THEME_KEY` / `BRAND_TO_DS_EXTRA`
in `app/branding.py`; the chrome side reuses `THEME_CSS_VAR_MAP` from
`app/instance_config.py`, so a brand recolors exactly what an operator
`theme:` block can.

Precedence on the chrome, most specific last: brand → `theme:` keys. A
hand-set `theme.primary` still wins over the brand. For the nav style:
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

## Regenerating the bundled default

`app/brand_assets/agnes-paper.json` is generated, never hand-edited. When a
plain-hex `--ds-*` token in the `paper` block of
`app/web/static/css/design-tokens.css` changes:

```bash
python scripts/brand_from_tokens.py
```

`tests/test_brand_from_tokens.py` fails until you do.
