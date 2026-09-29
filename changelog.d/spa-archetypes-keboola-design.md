### Changed
- **`/admin/data-packages` and its detail page now render real
  `@keboola/design` components inside their React archetypes**, not just
  Agnes's legacy CSS vocabulary: buttons, the search input, the data table's
  body cells and the loading/empty/error state panel are DS components. A
  route composed from `IndexPage`/`DetailPage` picks up the design system
  automatically; no route or feature code changed. Table header cells,
  `Note`'s action link, `FacetFilter`, `PageHeader` and the confirm dialog
  stay on legacy markup — see `docs/frontend-spa.md` → *Design-system
  components inside archetypes* for why.

### Fixed
- **Every SPA page and Jinja-embedded island was rendering `@keboola/design`
  components without the design system's own compiled Tailwind stylesheet.**
  Vite hoists a stylesheet shared by more than one entry point (`src/main.tsx`
  and the `deck-preview` island both `import './styles.css'`) onto its own
  shared chunk instead of listing it under either entry's `css`; the SPA
  shell's manifest-to-`<link>` translation only ever read an entry's own
  `css`, so `src/main.tsx` had none and nothing ever linked the stylesheet.
  Every DS component anywhere in the app was missing its own layout/spacing
  utility classes as a result — most visibly the search input, which
  rendered at roughly half width with a misaligned, oversized icon. Fixed by
  walking a manifest entry's `imports` recursively for shared CSS.
- **The DS's own `--border` design token collided with a legacy CSS custom
  property of the same name** (`app/web/static/style-custom.css`), now that
  the SPA mount correctly loads the DS stylesheet above: the DS scopes its
  own `--border` (an unprefixed RGB triplet) to `#agnes-spa`, which
  outranks the legacy `:root` declaration inside the SPA and made the
  legacy `.btn-secondary` shorthand invalid, dropping its border entirely.
  Split into longhands so only `border-color` depends on the colliding
  name — a no-op outside the SPA mount, where the collision does not occur.
- **`@keboola/design` components on SPA pages were painted in the design
  system's own default palette** — a blue focus ring and slate fills no Agnes
  theme uses — and on the paper theme the search field showed a white box
  inside a tinted one. The components now take every colour from the active
  theme (and dark mode, and an instance's `theme:` overrides), and the paper
  theme's input styling no longer reaches inside them.
