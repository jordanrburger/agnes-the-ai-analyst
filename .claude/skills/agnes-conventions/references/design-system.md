# Reference: Agnes design system (tokens, themes, layouts)

The binding visual standard for the shared static CSS under
`app/web/static/` (the `--ds-*` tokens, the theme blocks and the rail). Every
page is React and takes its look from the patterns and `@keboola/design`:
start from `web/src/patterns/README.md`. The look is token-driven and
theme-switched: you never hardcode a palette, and you never change the default
chrome for existing instances.

## Architecture in one paragraph

The SPA document (`app/web/templates/spa_document.html`) stamps two
attributes on `<html>`: `data-theme` (palette — `paper` default since Wave 0
(2026-08) | `blue` | `navy` | `dark` | `auto`) and `data-ui-layout` (always
`"rail"`, a hard-wired literal). All colors, type, radii, shadows, and
motion come from `--ds-*` custom properties declared in
`app/web/static/css/design-tokens.css`; `blue`, `dark` and `paper` are
`:root[data-theme="…"]` override blocks there, `navy` is the bare `:root`
base palette (no scoped block of its own), and `auto` is resolved to
`dark` or the light default per `prefers-color-scheme` before the
stylesheets load (`_theme_resolve.html`). Operators still pick the
theme via `instance.theme` (env: `AGNES_INSTANCE_THEME`) — an explicit
choice always wins, so `blue` (or any other non-`paper` value) still
renders correctly for an instance that sets it. `instance.ui_layout` /
`AGNES_UI_LAYOUT` are tolerated but inert (ignored with a one-time
startup warning) — there is no second chrome left to opt into.

The static sheets keep only rules something still renders:
`scripts/css_unused.py` lists every class and `--ds-*` token they define that
no consumer names, and `scripts/verify_syncmap.py` fails when one appears
outside `tests/snapshots/css_unused.txt`. Deleting the last use of a class
deletes its rules in the same change.

## The paper theme (issue #896 prototype)

`paper` is the theme half of the prototype look (issue #896), and has
been the default since Wave 0 (2026-08): warm paper canvas (`--ds-bg`),
white panels, ONE emerald accent (`--ds-primary`), Inter-first type
with tight negative headline tracking, pill CTAs, hairline slate
borders, calm shadows. The rail-navigation half of the prototype look
is no longer a separate opt-in — the rail is the only chrome, under
every theme. Shape/typography rules that aren't expressible as color
tokens live in `app/web/static/css/paper-skin.css` — every selector
there is scoped to `[data-theme="paper"]`, so an instance that
explicitly sets `blue` still renders the pre-redesign shapes; the rail
chrome CSS is `app/web/static/css/rail.css`, scoped to
`html[data-ui-layout="rail"]` — an attribute that is now a hard-wired
literal rather than a live switch, so that sheet is effectively always
active.

## Non-negotiable rules for agents

1. **Tokens only.** In CSS reach for an existing `--ds-*` token before
   inventing a value. Legacy `var(--primary)` is banned in new code, and
   new code reads a colour role (rule 4a), not `var(--ds-primary)`.
2. **Never break an explicitly-configured theme.** `paper` (rail
   chrome) is what every instance renders by default since Wave 0
   (2026-08); an operator who sets `instance.theme: blue` still gets a
   fully correct blue render. A NEW theme value ships as its own
   opt-in scoped block (`[data-theme="<name>"] …`), never by mutating
   an existing theme's block. There is only one chrome (`rail`) —
   `topnav` was retired in the same wave, so there is no second chrome
   to preserve. `tests/test_ui_layout_theme.py::TestPaperThemeAssets` +
   `TestResourceColourTokens` guard the token/skin contract that
   replaced the old "default page keeps `.app-header`" chrome-parity
   guard.
3. **Scoped skin sheets.** Anything paper-specific goes in
   `paper-skin.css` under a `[data-theme="paper"]` selector; anything
   rail-specific in `rail.css` under `html[data-ui-layout="rail"]`.
   Both sheets are loaded globally on every page and are ACTIVE by
   default (paper + rail is what every instance renders unless
   configured otherwise) — they MUST stay fully inert for an instance
   that explicitly sets `instance.theme: blue` (scoping is
   contract-tested).
4. **One accent vocabulary per meaning:**
   - `--ds-action*` (primary CTA) and `--ds-accent*` (links, focus,
     selected states) — the brand colour, read through these roles rather
     than `--ds-primary`. Never for category labels.
   - `--ds-kind-{data,plugin,memory,library,recipe}` + `-soft` — the
     categorical "sticker" palette for entity-kind tags. Never the
     brand primary, so categories can't be mistaken for actions.
   - `--ds-assistant` / `--ds-assistant-dark` / `--ds-assistant-soft` /
     `--ds-assistant-line` — the assistant **Agnes's** identity accent
     (sky blue). The ONE accent for "Agnes said / suggests this / is
     showing you around" surfaces: the guided tour, the "Ask Agnes"
     affordances and detail-page card, assistant voice cards, and the
     "Agnes is using…" pill. Deliberately distinct from
     `--ds-primary` so the assistant voice reads as its own accent. Never reused for structural UI. (This family was
     `--ds-kai-*` until the assistant name was retired; the rename
     preserved the exact colors, and `--ds-kai-*` is defined nowhere —
     writing it leaves the surface uncoloured.)
   - Status: `--ds-accent-{info,warn,success,danger}-{bg,ink,line}`.
4a. **Colour: read a role, never a raw colour.** New UI reads the role tokens in
   `app/web/static/css/color-roles.css`, which today point at the current
   colours, so switching a component to a role changes nothing on screen.
   Roles exist wherever the app's tokens are loaded: `spa_document.html`,
   `spa_document_bare.html`, the Space map island and Storybook (a test
   keeps every `design-tokens.css` loader paired with the roles). Published
   artifact code (`app/web/static/artifacts/*`) runs without the app's
   stylesheets and keeps its own `--pub*` / `--agnes-*` defaults.
   - **Roles** — `--ds-action*` (the one main action), `--ds-accent*` (links,
     focus, selection, toggles), `--ds-ai*` (only where you talk to Agnes),
     `--ds-status-{success,warn,danger,info}-*` (always with a word or icon;
     amber only when a person is needed), `--ds-family-{knows,cando,made}*`
     (what a thing is), `--ds-chart-1…8` / `--ds-chart-seq-*` /
     `--ds-chart-div-*` (charts in the app; artifact documents get their
     chart palette from the artifact design kit). Text and surfaces keep
     `--ds-text-*`, `--ds-surface*` and `--ds-border*`.
   - **Identity** — people, agents and knowledge-map types use the fourteen
     tones in `web/src/patterns/identityColors.ts`; the app chart palette
     uses the same tones.
   - **Scales** — `app/web/static/css/color-scales.css`, generated by
     `scripts/generate_colour_scales.py` (OKLCH, 12 steps). Only the role layer
     reads them. Edit the generator, never the CSS.
   - **Guards** (`tests/test_colour_system.py`): every `--ds-*` read is
     defined, only the role layer reads `--ds-scale-*`, the count of
     hard-coded colours per file only goes down (`python
     scripts/colour_ratchet.py --write` locks a gain in), and the duplicate
     warn/info/surface names get no new readers. The contrast test checks
     the role pairs at AA in the new-look paper theme; the known gaps it
     lists may only shrink.
4b. **No fixed-value inline styles in React.** A fixed `style={{…}}` in
   `web/src` becomes a `@keboola/design` or pattern prop, or a `tw:` class on
   the design scale (`tw:gap-*`, `tw:p-*`, `tw:text-xs/sm/base/lg/xl`,
   `tw:rounded-md/sm/card`). Only classes the precompiled design-system sheet
   contains work (`web/src/tailwind-classes-exist.test.ts`); `tw:` utilities
   are layered, so an unlayered page or pattern rule on the same element still
   wins over them. Colours stay on their role token: the design system's colour
   utilities (`tw:text-muted-foreground`, `tw:bg-muted`) do not follow the roles
   in both looks. Inline stays for values computed at runtime (geometry, chart
   colours, CSS variables set from data). `scripts/inline_style_ratchet.py` (CI `guards` job)
   counts `style={{` per file and in total and only lets it shrink; `python
   scripts/inline_style_ratchet.py --write` locks a gain in.

5. **One button style per job (decision D23).** `primary` is the one
   main action; `secondary` (a primary-tinted fill, no border) is every
   other visible action; `ghost` (classic) / `invisible` (React) is a
   quiet control and every Cancel in a dialog or panel; `danger` is a
   button that deletes or revokes (row Delete, danger zone, destructive
   Confirm). React `outline` is retired and lint-refused.
   Never restyle `.btn-*` in page CSS to get another look.
6. **Shape contrast is meaningful.** Every labelled button — primary,
   secondary, ghost, toolbar CTA, detail-header CTA — wears
   `--ds-radius-btn` (10px, decision D21), the same radius as the toolbar controls and
   inputs it stands beside. Pill radius (`--ds-radius-pill`) is the
   BADGE language: category tags, status chips, counters, avatars, dots,
   and circular icon-only buttons. Never on a labelled button, never on
   an input. Dense per-row actions keep tight ~8px corners.

   **Corollary — "you can change this" is a FORM signal, not a hue.** Where a
   control and a read-out sit in the same strip, the container separates them:
   *filled* = the action, *outlined* = a state you can change, *bare text* = a
   state you cannot. Add a chevron to anything that opens a dialog or menu, so
   the cue survives colour-blindness and greyscale (WCAG 1.4.1), and give it a
   ≥24px box (WCAG 2.2 SC 2.5.8) — an adjacent control of similar size denies it
   the spacing exemption. Do NOT reach for `--ds-primary` at rest to mean
   "interactive" on a surface that already spends primary on hover/focus: on a
   card whose `:hover` warms the title and whose `:focus-within` draws a primary
   ring, primary ink reads as "the pointer is here", not as "this is a control",
   and the local hover then has to out-shout the ambient one. Answer hover with a
   *background* change instead — a different channel from a card's elevation
   hover, so the two can't be confused. Worked example: `.fbar-card__access` in
   `filter_toolbar.css`, outlined on the card where it shares a bar with the
   primary action.
6. **Heroes:** the `--ds-hero-*` family stays DARK under paper (the one
   "night" moment: the /home install hero, terminal mockups). Don't
   hand-build heroes; don't assume ink color — use tokens.

7. **Motion:** use `--ds-motion-{fast,med,slow}` +
   `--ds-ease-{standard,enter}`; honor `prefers-reduced-motion` on
   anything that moves.
8. **The rail is the only chrome.** It is React (`web/src/chrome/`,
   `AppRail.tsx`), mounted by `_app_rail_react.html` and styled by
   `rail.css`. Admin is ONE destination (`/admin`); its inventory lives once
   in `app/web/admin_nav.py`. Add an admin page there — never by growing the
   rail. Every row shares one height (`--rail-row-h`) and the active
   destination is the ONLY tinted row — never add a standing CTA tint.
9. **Verify visually.** After any change to a shared sheet, run the app
   and screenshot the default (`paper`), `dark` and an explicit
   `AGNES_INSTANCE_THEME=blue` or `navy`. A page that only looks right in one
   mode is not done.

## Where things live

| Concern | File |
|---|---|
| Token palettes (all themes) | `app/web/static/css/design-tokens.css` |
| Paper shape/type skin | `app/web/static/css/paper-skin.css` |
| Rail chrome CSS | `app/web/static/css/rail.css` |
| Rail chrome markup (the only chrome) | `web/src/chrome/AppRail.tsx` |
| Theme/layout resolvers | `app/instance_config.py` (`get_instance_theme`, `get_ui_layout` — the latter always returns `"rail"`) |
| Config surface | `app/api/config_surface.py`; docs `docs/CONFIGURATION.md` |
| Guards | `tests/test_design_system_contract.py`, `tests/test_ui_layout_theme.py`, `scripts/css_unused.py` |

## Adding a new theme

1. Add the value to the whitelist in `get_instance_theme()`.
2. Add `:root[data-theme="<name>"]` in `design-tokens.css` overriding
   BOTH families: the `--ds-*` set AND the legacy compat shims
   (`--primary`, `--background`, `--surface`, `--text-*` …) — follow
   the `paper`/`dark` blocks as the template.
3. If the theme needs shape/type changes, add a scoped skin sheet and
   link it from `spa_document.html`.
4. Extend `tests/test_ui_layout_theme.py` with the new value.
5. Document in `docs/CONFIGURATION.md` + `config/instance.yaml.example`.

## SPA pages and the compiled design-system stylesheet

React pages (`web/`) import `@keboola/design/styles/compiled` once in
`web/src/styles.css`. Two rules keep it from fighting the static sheets:

- **Tokens flow one way.** The shell emits the instance brand's `--ds-*` tokens
  scoped to `#agnes-spa`, `[data-agnes-spa-portal]` and every
  `.tailwindcss-preflight` design-system root wherever it lands
  (`app/branding.py::SPA_TOKEN_SELECTOR`), so a Radix layer portalled into
  `<body>` (menu, popover, select, tooltip) wears the brand and the dark palette
  without a `container` prop; `web/gates/spa-portal-tokens.spec.ts` guards it.
  React components read tokens; they
  never define colours. There is no lint rule for raw `#hex` under `web/src/`
  yet — the static-CSS contract test does not see TypeScript — so this one is
  on review until there is.
- **Preflight is scoped.** `.tailwindcss-preflight` sits on the Radix portal
  container only. Do not add it to `#agnes-spa` or `<body>` — it would reset
  the static sheets' rules around the mount point.

Theme switching (`data-theme`) and the rail layout (`data-ui-layout`) come
from the SPA document, so a React page renders in whatever theme the chrome
around it uses.
