# Data Packages index on React: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move `/admin/data-packages` to React. It is the third SPA page and the second one built on `IndexPage`. It has two lists on one page: Data Packages and Memory Domains, each with search, a facet filter, chips and a count, plus a warning strip above them.

**Architecture:** The work lands as three PRs, because a missing pattern element is a pattern change and needs its own PR (`.claude/rules/frontend-patterns.md`).
- **PR 1** grows `IndexPage` with three things, all backward compatible:
  - `IndexSection`, a titled list with its own toolbar, body and empty state;
  - a faceted filter (`FacetFilter` plus the pure `facets.ts`);
  - a page-level `notice` slot.
- **PR 1b** carries the section tab strip into React: an opt-in `section_tabs` key on the route entry, resolved by the server into the bootstrap, a `SectionTabs` pattern, and an `IndexPage.tabs` slot under the header. It branches from `main` after PR 1 and merges before PR 2's flip.
- **PR 2** adds the page:
  - a typed read model `GET /api/admin/data-packages/overview`, lifted verbatim out of the Jinja handler, so both twins render from one computation;
  - the React route;
  - the gates entry;
  - the `spa: true` flip;
  - the scorecard row.

**Tech Stack:** React 19, TanStack Router and Query, Vitest with Testing Library, and Playwright gates on the frontend. FastAPI and pydantic on the backend.

**Spec:**
- `docs/superpowers/specs/2026-09-25-web-page-archetype-inventory.md` §4: what Index owns.
- `docs/superpowers/plans/2026-09-23-frontend-spa-shell-and-pilot.md`, "Decision gate after Plan C".
- The precedent for PR 2 is `docs/superpowers/plans/2026-09-25-archetypes-and-package-detail.md`, Tasks 5–8, which covers the read-model service, the API, the route and the flip.

## Global Constraints

- **Parity with the legacy twin.** The React page matches `/_legacy/admin/data-packages` for every role. The structure gate must pass: the same text records and the same visible actions, meaning links, buttons and form fields with their kind and disabled state.
- **Shared filter wording.** The count reads `N packages` when unfiltered and `V of N packages` when filtered; the singular drops the trailing `s`. A chip reads `Label: v1, v2, v3 +K` and shows at most 3 values. The trailing chip is `Clear all`. The menu footer has `Clear` and `Done`. The no-results text is `No packages match these filters.` or `No memory domains match these filters.`. All of this is copied from `app/web/static/js/filter_toolbar.js` and the template.
- **Facet semantics.** Facets combine with AND. Values within one facet combine with OR. A `multi` facet reads its row value as a set: a row matches when any of its values is selected. A facet offers only values that occur in the rows.
- **Budgets.** Initial JS stays at or under 150 KB gzip. The page chunk is lazy.
- **Archetype guard.** The route's root is exactly one `IndexPage`, and `bespoke.json` stays `{ "routes": {} }`.
- **Backend.** The overview handler is a plain `def` with `require_admin`. The literal `/overview` is declared before `/{pkg_id}`. Package ids are `pkg_<12 hex>`, so the two cannot collide. The route needs:
  - an audit-posture entry in `src/audit_posture.py`;
  - a REST-only reason in `tests/test_documentation_api_triple_surface.py`;
  - an openapi snapshot regen (`make update-openapi-snapshot`, then restore `info.version` to `1.3.0`);
  - `pnpm --dir web gen:api`.
- **Repository hygiene.**
  - No customer names or hosts; use `example.com`.
  - `changelog.d/` fragments only.
  - No new DuckDB app-state.
  - The only AI attribution is the commit trailer and the PR footer.
- **Checks before each push:**
  1. `source .venv/bin/activate`
  2. `.venv/bin/pytest tests/ connectors/ --lane impacted -n auto -q`
  3. `--lane fast`
  4. `pnpm --dir web check`
  5. The gates: `AGNES_GATES_PORT=8103 web/gates/serve.sh start`, then `AGNES_GATES_BASE_URL=http://127.0.0.1:8103 pnpm --dir web gates`, then `web/gates/serve.sh stop`. Port 8102 belongs to another worktree's server on this host.

---

## Decision: `IndexPage` grows; the page is not bespoke

**The question.** `/admin/data-packages` holds two independent lists on one page. Each has its own section head (a title, a count and actions), its own search and faceted filter, its own table and its own empty state. A warning strip sits above both. `IndexPage` today renders exactly one list with one search box and no facets. Either the archetype grows, or the page goes into `bespoke.json`.

**Survey of the 32 Index pages** in the archetype inventory (template greps: `<table` count / `<h2` count / `.fbar` count):

| Page | tables | h2 sections | fbar |
|---|---|---|---|
| `library.html` | 2 | 4 | 4 |
| `admin_data_packages.html` | 2 | 2 | 4 |
| `admin_users.html` | 2 | — | — |
| `skills.html` | — | 2 | — |
| `admin_sessions.html` | — | 2 | — |
| `artifacts_design_systems.html` | — | 2 | — |
| `me_artifact_watches.html` | — | 3 | — |

Five pages run `FilterToolbar.init`: `admin_data_packages`, `admin_agents`, `library`, `agents` and `semantic_layer_list`.

**Decision.** Grow `IndexPage`.
- Multi-section index pages are 5–7 of 32, and faceted filtering is 5 of 32.
- The bespoke budget is about 3 pages across the whole migration.
- If this page went bespoke, the same answer would apply to the Library, Skills and the Agents list. That would use up the budget within one wave and leave the archetype as a single-list toy.
- The inventory's §4 already names filters as part of what Index owns. The gap is in the implementation, not in the definition.

**Shape.**
- `IndexPage` gains:
  - `notice?: ReactNode`, rendered between the intro and the lists;
  - `sections?: ReactNode`, one or more `<IndexSection>` elements. With `sections`, the single-list props (`query`, `search`, `primaryAction`, `body`) are not passed. The props type is a discriminated union, so a page cannot pass both.
- `IndexSection<T>` is one list: a head (title, a count or other trailing readout, and actions), a toolbar (search and `FacetFilter`), a body (`IndexBody`) and its states.
- Sections are passed as elements, not as a typed array, because two sections have unrelated row types (`PackageRow`, `DomainRow`). A `sections: IndexSectionProps<unknown>[]` array would erase them.
- The single-list mode keeps its API and renders exactly as today. The pilot (`/admin/knowledge-digests`) and the package detail page are untouched. `IndexPage.test.tsx` stays green without edits, which is the proof.
- Facet logic is pure (`facets.ts`) and unit-tested apart from any DOM. `FacetFilter` is the view, reusing the legacy `.fbar*` classes from `css/filter_toolbar.css`, which the route lists as a stylesheet. The markup therefore matches the twin's look and its visible actions without a React copy of the CSS.

**Rejected.**
- A bespoke page: it spends the budget and ducks a recurring need.
- A new `MultiIndexPage` archetype: it is a fourth archetype for what is still one Index idea, and the archetype guard, the stories and the docs would all multiply.
- Two stacked `IndexPage`s: the guard requires exactly one archetype root, and there would be two page headers.

---

## File structure

**PR 1: the pattern change**
- Create: `web/src/patterns/facets.ts`: types and pure functions (`Facet`, `FacetSelection`, `facetOptions`, `applyFacets`, `chipText`, `countText`).
- Create: `web/src/patterns/facets.test.ts`
- Create: `web/src/patterns/FacetFilter.tsx`: Filter button, category menu, chips.
- Create: `web/src/patterns/FacetFilter.test.tsx`
- Create: `web/src/patterns/IndexSection.tsx`: one titled list.
- Create: `web/src/patterns/IndexSection.test.tsx`
- Modify: `web/src/patterns/IndexPage.tsx`: `notice` and the `sections` union.
- Modify: `web/src/patterns/IndexPage.test.tsx`: add sections and notice cases only.
- Modify: `web/src/patterns/index.ts`: exports.
- Modify: `web/src/patterns/patterns.css`: `.index-section` spacing only.
- Modify: `docs/frontend-spa.md`, "Patterns": document sections and facets.
- Create: `changelog.d/spa-index-sections-facets.md` (Fixed for the "0" badge on the legacy Filter button, and Internal).

`.claude/rules/frontend-patterns.md` asks for a story with each pattern change, but `web/` has no Storybook: no `*.stories.tsx` and no Storybook config. The vitest harnesses in `FacetFilter.test.tsx`, `IndexSection.test.tsx` and `IndexPage.test.tsx` are the example usage, each mounting the pattern the way a route does, and `docs/frontend-spa.md` carries the composed example. Setting up Storybook is its own change, not part of this plan.

**PR 1b: the section tab strip**
- Modify: `app/web/spa.py`: `SpaRoute.section_tabs`, the parser, `_route_entry`.
- Modify: `tests/test_spa_shell.py`
- Modify: `web/src/bootstrap.ts`: the route entry's `section_tabs`, `sectionTabsFor`.
- Create: `web/src/patterns/SectionTabs.tsx`, `web/src/patterns/SectionTabs.test.tsx`
- Modify: `web/src/patterns/IndexPage.tsx`, `IndexPage.test.tsx`: the `tabs` slot.
- Modify: `web/src/patterns/index.ts`: exports.
- Modify: `docs/frontend-spa.md`: the route-entry table and the `IndexPage` section.
- Create: `changelog.d/spa-section-tabs.md` (Internal).

**PR 2: the page**
- Create: `app/services/data_packages_overview.py`: the read model, lifted from `admin_data_packages` in `app/web/router.py`.
- Modify: `app/web/router.py`: the handler renders from the service.
- Modify: `app/api/data_packages.py`: `GET /overview`.
- Create: `tests/test_api_data_packages_overview.py`
- Create: `app/web/static/css/admin_data_packages.css`: the template's inline `.adp-*` block, moved.
- Modify: `app/web/templates/admin_data_packages.html`: link the sheet instead of the inline block.
- Create: `web/src/features/data-packages-index/{api.ts,types.ts,columns.tsx,facets.ts}`
- Create: `web/src/features/data-packages-index/columns.test.tsx`
- Create: `web/src/routes/admin/data-packages/index.tsx`
- Create: `web/src/routes/admin/data-packages/index.test.tsx`
- Modify: `web/spa-routes.json`: the entry, flipped last.
- Modify: `web/gates/pages.json`: keep `/admin/data-packages`; add it to the structure set if the gates key off `spa: true`.
- Modify: `tests/test_web_admin_data_packages*.py`: re-point to `/_legacy/admin/data-packages`.
- Modify: `docs/frontend-spa.md`: the scorecard row.
- Create: `changelog.d/spa-admin-data-packages-index.md` (Changed).

---

# PR 1: sections, facets and notice in `IndexPage`

### Task 1: Pure facet logic

**Files:**
- Create: `web/src/patterns/facets.ts`
- Test: `web/src/patterns/facets.test.ts`

**Interfaces:**
- Produces:
  - `Facet<T> { key: string; label: string; values: (row: T) => string[]; multi?: boolean }`
  - `FacetSelection = Readonly<Record<string, readonly string[]>>`
  - `facetOptions<T>(rows: T[], facet: Facet<T>): string[]`
  - `applyFacets<T>(rows: T[], facets: Facet<T>[], sel: FacetSelection): T[]`
  - `appliedCount(sel: FacetSelection): number`
  - `chipValues(values: readonly string[]): string`
  - `countText(visible: number, total: number, noun: string): string`

- [ ] **Step 1: Write the failing test**

```ts
// web/src/patterns/facets.test.ts
import { describe, expect, it } from 'vitest'
import {
  applyFacets,
  appliedCount,
  chipValues,
  countText,
  facetOptions,
  type Facet,
} from './facets'

interface Row {
  name: string
  shared: string
  tier: string[]
  cat: string
}
const rows: Row[] = [
  { name: 'a', shared: 'Shared', tier: ['Automatic'], cat: 'Finance' },
  { name: 'b', shared: 'Shared', tier: ['Automatic', 'Optional'], cat: '' },
  { name: 'c', shared: 'Not shared', tier: [], cat: 'Sales' },
]
const shared: Facet<Row> = { key: 'shared', label: 'Sharing', values: (r) => [r.shared] }
const tier: Facet<Row> = {
  key: 'tier',
  label: 'Access for any group',
  values: (r) => r.tier,
  multi: true,
}
const cat: Facet<Row> = { key: 'cat', label: 'Category', values: (r) => (r.cat ? [r.cat] : []) }

describe('facetOptions', () => {
  it('offers only values that occur, sorted, never blank', () => {
    expect(facetOptions(rows, cat)).toEqual(['Finance', 'Sales'])
    expect(facetOptions(rows, tier)).toEqual(['Automatic', 'Optional'])
  })

  it('keeps a selected value the rows no longer carry', () => {
    expect(facetOptions(rows, cat, ['Legal', 'Sales'])).toEqual(['Finance', 'Legal', 'Sales'])
  })
})

describe('applyFacets', () => {
  it('passes every row with nothing selected', () => {
    expect(applyFacets(rows, [shared, tier], {})).toHaveLength(3)
  })
  it('ORs within a facet', () => {
    expect(applyFacets(rows, [shared], { shared: ['Shared', 'Not shared'] })).toHaveLength(3)
  })
  it('ANDs across facets', () => {
    const out = applyFacets(rows, [shared, cat], { shared: ['Shared'], cat: ['Finance'] })
    expect(out.map((r) => r.name)).toEqual(['a'])
  })
  it('matches a multi facet when any of the row values is selected', () => {
    expect(applyFacets(rows, [tier], { tier: ['Optional'] }).map((r) => r.name)).toEqual(['b'])
  })
  it('drops a row with no value for a selected facet', () => {
    expect(applyFacets(rows, [tier], { tier: ['Automatic'] }).map((r) => r.name)).toEqual([
      'a',
      'b',
    ])
  })
})

describe('wording copied from filter_toolbar.js', () => {
  it('counts', () => {
    expect(countText(3, 3, 'package')).toBe('3 packages')
    expect(countText(1, 1, 'package')).toBe('1 package')
    expect(countText(1, 3, 'package')).toBe('1 of 3 packages')
  })
  it('collapses chip values past three', () => {
    expect(chipValues(['a', 'b'])).toBe('a, b')
    expect(chipValues(['a', 'b', 'c', 'd', 'e'])).toBe('a, b, c +2')
  })
  it('counts applied values, not facets', () => {
    expect(appliedCount({ shared: ['Shared'], tier: ['Automatic', 'Optional'], cat: [] })).toBe(3)
  })
})
```

- [ ] **Step 2: Run the test and confirm it fails**

Run: `pnpm --dir web vitest run src/patterns/facets.test.ts`
Expected: FAIL, `Failed to resolve import "./facets"`.

- [ ] **Step 3: Implement**

```ts
// web/src/patterns/facets.ts
/** Faceted filtering for an IndexSection — the semantics of the legacy
    `app/web/static/js/filter_toolbar.js`, as pure functions: AND across
    facets, OR within one, and a `multi` facet reads its row value as a set.
    The wording helpers copy that file's strings so a flipped page's count
    and chips read exactly as its `/_legacy` twin's. */

/** One multi-select category of the Filter menu — deliberately only the
    basic mode of `filter_toolbar.js`. Its exclusive (radio), default-selection,
    search-spanning and toggle modes are not modelled; a page that needs one
    adds it here as a pattern change, rather than working around this type. */
export interface Facet<T> {
  key: string
  label: string
  /** The row's value(s) for this facet. An empty array means "no value". */
  values: (row: T) => string[]
  /** Informational: the row carries a set. Matching is the same either way. */
  multi?: boolean
}

export type FacetSelection = Readonly<Record<string, readonly string[]>>

const CHIP_MAX_VALUES = 3

/**
 * A facet's options: every value its rows carry, plus `keep` — the values
 * already selected — so a selection that outlived its rows (the query
 * refreshed) stays in the menu, where it can be unticked.
 */
export function facetOptions<T>(
  rows: T[],
  facet: Facet<T>,
  keep: readonly string[] = [],
): string[] {
  const seen = new Set<string>(keep)
  for (const row of rows) for (const v of facet.values(row)) if (v !== '') seen.add(v)
  return [...seen].sort((a, b) => a.localeCompare(b))
}

export function applyFacets<T>(rows: T[], facets: Facet<T>[], sel: FacetSelection): T[] {
  const active = facets.filter((f) => (sel[f.key]?.length ?? 0) > 0)
  if (active.length === 0) return rows
  return rows.filter((row) =>
    active.every((f) => {
      const wanted = sel[f.key]!
      return f.values(row).some((v) => wanted.includes(v))
    }),
  )
}

export function appliedCount(sel: FacetSelection): number {
  return Object.values(sel).reduce((n, vs) => n + vs.length, 0)
}

export function chipValues(values: readonly string[]): string {
  if (values.length <= CHIP_MAX_VALUES) return values.join(', ')
  return `${values.slice(0, CHIP_MAX_VALUES).join(', ')} +${values.length - CHIP_MAX_VALUES}`
}

export function countText(visible: number, total: number, noun: string): string {
  const plural = noun + (total === 1 ? '' : 's')
  return visible === total ? `${total} ${plural}` : `${visible} of ${total} ${plural}`
}
```

- [ ] **Step 4: Run the test and confirm it passes**

Run: `pnpm --dir web vitest run src/patterns/facets.test.ts`
Expected: PASS, 9 tests.

- [ ] **Step 5: Commit**

```bash
git add web/src/patterns/facets.ts web/src/patterns/facets.test.ts
git commit -m "Add pure facet filtering for IndexPage sections"
```

### Task 2: `FacetFilter`, the Filter button, menu and chips

**Files:**
- Create: `web/src/patterns/FacetFilter.tsx`
- Test: `web/src/patterns/FacetFilter.test.tsx`
- Modify: `app/web/static/css/filter_toolbar.css`: `.fbar-filter__n[hidden] { display: none; }`. The badge's `display: inline-grid` is an author rule and beats the UA `[hidden]` one, so the legacy toolbar showed a "0" badge on every unfiltered list. The fix lands in the shared stylesheet, so both twins lose it in one change.

**Interfaces:**
- Consumes: `Facet`, `FacetSelection`, `facetOptions`, `appliedCount` and `chipValues` from Task 1.
- Produces:
  - `FacetFilterProps<T> { label: string; facets: Facet<T>[]; rows: T[]; selection: FacetSelection; onChange: (s: FacetSelection) => void }`
  - `FacetFilterProps<T>` also takes `menu?: FacetMenu`, the open state lifted by `useFacetMenu()` so a chip can reopen the menu at its category in single-category mode (`menu.openAt(key)`; `menu.single` says which form is open).
  - `FacetChips<T>({ facets, selection, onChange, onEdit? })`. It renders the chip row and is placed below the toolbar by `IndexSection`.
  - `submenuPosition(host, row, size, viewport): { left, top }`, the pure placement of a category's options.

**Markup contract.**
- `FacetFilter` renders the legacy class names so `css/filter_toolbar.css` styles it:
  - `.fbar-filter`
  - `.fbar-filter__btn`, with the text `Filter`, an `.fbar-filter__n` badge that is hidden at 0, `aria-haspopup="true"` and `aria-expanded`
  - `.fbar-menu.fbar-menu--cats` with `role="menu"`, `aria-label={label}`, rendered only while open
  - one `.fbar-cat` per facet that has options, with a `.fbar-cat__btn` that opens its `.fbar-cat__pop` of `label.fbar-menu__opt > input[type=checkbox]`
  - `.fbar-menu__foot` with `Clear` and `Done`
- `.fbar-cat__pop` is `position: fixed; top: 0; left: 0` in `filter_toolbar.css`, so the options must be placed from live rects, as `filter_toolbar.js`'s `placeSubmenu` does. Otherwise they open in the viewport corner. They go right of the menu panel, flip left when that overflows, then clamp inside the viewport, level with their own row. A `useLayoutEffect` places them before paint and again on `resize` and on `scroll` (capture phase). At phone width the stylesheet makes them `position: static`, and the inline position is cleared.
- `FacetChips` renders nothing when no value is applied. Otherwise it renders `.fbar-chips` with one `.fbar-chip` per facet, then a trailing `button.fbar-chips__clear` `Clear all`. Each chip holds:
  - a `button.fbar-chip__edit` labelled `Edit filter — <Label>: <values>`, holding `.fbar-chip__label` `Label:` and `.fbar-chip__vals`. It opens the menu in single-category mode, as `filter_toolbar.js`'s `openCategory(key, true)`: the menu gets `fbar-menu--single` and `data-single-cat=<key>`, that category's `.fbar-cat` gets `is-single`, and focus lands on its first option. `filter_toolbar.css` then hides the other categories and the footer. Closing drops the mode, so the Filter button always opens the full menu;
  - a `button.fbar-chip__x` `×` labelled `Clear <Label> filter`.
  These match `filter_toolbar.js`: the structure gate counts buttons, so the chip must hold two.
- The legacy menu sits in the DOM with the `hidden` attribute, so the structure gate never counts its buttons. React leaves the menu out entirely while it is closed, which gives the same inventory.

- [ ] **Step 1: Write the failing test**

```tsx
import { fireEvent, render, screen } from '@testing-library/react'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import {
  FacetChips,
  FacetFilter,
  menuMaxHeight,
  submenuPosition,
  useFacetMenu,
} from './FacetFilter'
import type { Facet, FacetSelection } from './facets'

interface Row {
  shared: string
  cat: string
}
const rows: Row[] = [
  { shared: 'Shared', cat: 'Finance' },
  { shared: 'Not shared', cat: '' },
]
const facets: Facet<Row>[] = [
  { key: 'shared', label: 'Sharing', values: (r) => [r.shared] },
  { key: 'cat', label: 'Category', values: (r) => (r.cat ? [r.cat] : []) },
  { key: 'empty', label: 'Never offered', values: () => [] },
]

// Eleven owners — one past the point where a category grows a search field.
const OWNERS = ['Ada', 'Bo', 'Cy', 'Di', 'Ed', 'Fay', 'Gus', 'Hal', 'Ivy', 'Jo', 'Kim']
const manyRows = OWNERS.map((o) => ({ shared: 'Shared', cat: o }))

function Harness({ initial = {}, data = rows }: { initial?: FacetSelection; data?: Row[] }) {
  const [sel, setSel] = useState<FacetSelection>(initial)
  const menu = useFacetMenu()
  return (
    <>
      <FacetFilter
        label="Filter data packages"
        facets={facets}
        rows={data}
        selection={sel}
        onChange={setSel}
        menu={menu}
      />
      <FacetChips facets={facets} selection={sel} onChange={setSel} onEdit={menu.openAt} />
    </>
  )
}

describe('FacetFilter', () => {
  it('keeps the menu out of the DOM until opened', () => {
    render(<Harness />)
    expect(screen.queryByRole('menu')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    expect(screen.getByRole('menu', { name: 'Filter data packages' })).toBeTruthy()
  })

  it('omits a facet with no options', () => {
    render(<Harness />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    expect(screen.queryByText('Never offered')).toBeNull()
  })

  it('selects a value, badges the button and grows one chip per facet', () => {
    render(<Harness />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.click(screen.getByRole('button', { name: /^Sharing/ }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Shared' }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Not shared' }))
    fireEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(screen.queryByRole('menu')).toBeNull()
    expect(screen.getByRole('button', { name: /^Filter/ }).textContent).toContain('2')
    expect(screen.getByText('Sharing:')).toBeTruthy()
    expect(screen.getByText('Shared, Not shared')).toBeTruthy()
  })

  it('labels the chip controls as filter_toolbar.js does', () => {
    render(<Harness initial={{ shared: ['Shared'] }} />)
    expect(screen.getByRole('button', { name: 'Edit filter — Sharing: Shared' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Clear Sharing filter' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Clear all' }).className).toBe('fbar-chips__clear')
  })

  it('opens the menu in single-category mode when a chip is edited', () => {
    render(<Harness initial={{ shared: ['Shared'] }} />)
    fireEvent.click(screen.getByRole('button', { name: 'Edit filter — Sharing: Shared' }))
    const menu = screen.getByRole('menu')
    expect(menu.classList.contains('fbar-menu--single')).toBe(true)
    expect(menu.getAttribute('data-single-cat')).toBe('shared')
    expect(menu.querySelector('.fbar-cat.is-single')?.getAttribute('data-cat')).toBe('shared')
    expect(menu.querySelectorAll('.fbar-cat.is-single')).toHaveLength(1)
    expect(document.activeElement).toBe(menu.querySelector('.fbar-cat.is-single input'))
  })

  it('keeps a selected value its rows no longer carry, so the chip still edits it', () => {
    render(<Harness initial={{ cat: ['Gone'] }} />)
    fireEvent.click(screen.getByRole('button', { name: 'Edit filter — Category: Gone' }))
    const menu = screen.getByRole('menu')
    expect(menu.querySelector('.fbar-cat.is-single')?.getAttribute('data-cat')).toBe('cat')
    const stale = screen.getByRole('checkbox', { name: 'Gone' })
    fireEvent.click(stale)
    expect(screen.queryByText('Category:')).toBeNull()
  })

  it('drops single mode on close, so the Filter button opens the full menu', () => {
    render(<Harness initial={{ shared: ['Shared'] }} />)
    fireEvent.click(screen.getByRole('button', { name: 'Edit filter — Sharing: Shared' }))
    fireEvent.keyDown(document, { key: 'Escape' })
    fireEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    const menu = screen.getByRole('menu')
    expect(menu.classList.contains('fbar-menu--single')).toBe(false)
    expect(menu.hasAttribute('data-single-cat')).toBe(false)
    expect(menu.querySelector('.is-single')).toBeNull()
  })

  it('clears one facet from its chip and everything from Clear all', () => {
    render(<Harness initial={{ shared: ['Shared'], cat: ['Finance'] }} />)
    fireEvent.click(screen.getByRole('button', { name: 'Clear Sharing filter' }))
    expect(screen.queryByText('Sharing:')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Clear all' }))
    expect(screen.queryByText('Category:')).toBeNull()
  })

  it('Clear in the menu empties the selection but keeps the menu open', () => {
    render(<Harness initial={{ shared: ['Shared'] }} />)
    fireEvent.click(screen.getByRole('button', { name: /^Filter/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }))
    expect(screen.getByRole('menu')).toBeTruthy()
    expect(screen.queryByText('Sharing:')).toBeNull()
  })

  it('marks the Filter button is-active while anything is applied', () => {
    render(<Harness initial={{ shared: ['Shared'] }} />)
    const btn = screen.getByRole('button', { name: /^Filter/ })
    expect(btn.classList.contains('is-active')).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Clear all' }))
    expect(btn.classList.contains('is-active')).toBe(false)
  })

  it('gives a category of ten options no search field', () => {
    render(<Harness data={manyRows.slice(0, 10)} />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.click(screen.getByRole('button', { name: /^Category/ }))
    expect(screen.queryByRole('searchbox', { name: 'Search Category options' })).toBeNull()
  })

  it('searches the options of a category with more than ten, never the rows', () => {
    render(<Harness data={manyRows} />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.click(screen.getByRole('button', { name: /^Category/ }))
    const field = screen.getByRole('searchbox', { name: 'Search Category options' })
    expect(field.className).toBe('fbar-cat__searchinput')
    expect(field.parentElement?.className).toBe('fbar-cat__search')
    fireEvent.change(field, { target: { value: ' i ' } })
    const misses = document.querySelectorAll('.fbar-menu__opt--miss')
    // Di, Ivy and Kim contain an "i"; the other eight are marked, not removed.
    expect(misses).toHaveLength(8)
    expect(document.querySelectorAll('.fbar-menu__opt')).toHaveLength(11)
    expect(screen.getByRole('status', { hidden: true }).hidden).toBe(true)
    fireEvent.change(field, { target: { value: 'zz' } })
    expect(screen.getByRole('status').textContent).toBe('No matches')
  })

  it('clears the option search on Escape before closing the menu', () => {
    render(<Harness data={manyRows} />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.click(screen.getByRole('button', { name: /^Category/ }))
    const field = screen.getByRole('searchbox', { name: 'Search Category options' })
    fireEvent.change(field, { target: { value: 'zz' } })
    fireEvent.keyDown(field, { key: 'Escape' })
    expect(screen.getByRole('menu')).toBeTruthy()
    expect((field as HTMLInputElement).value).toBe('')
    expect(document.querySelectorAll('.fbar-menu__opt--miss')).toHaveLength(0)
    fireEvent.keyDown(field, { key: 'Escape' })
    expect(screen.queryByRole('menu')).toBeNull()
  })

  it('focuses the search field, not the first option, when a chip opens a long category', () => {
    render(<Harness data={manyRows} initial={{ cat: ['Ada'] }} />)
    fireEvent.click(screen.getByRole('button', { name: 'Edit filter — Category: Ada' }))
    expect(document.activeElement).toBe(
      screen.getByRole('searchbox', { name: 'Search Category options' }),
    )
  })

  it('re-measures the CSS cap on resize rather than reading back its own clamp', () => {
    const style = document.createElement('style')
    style.textContent = '.fbar-menu { max-height: 300px; }'
    document.head.append(style)
    const rect = vi
      .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
      .mockReturnValue({ top: 300, left: 0, right: 0, bottom: 0 } as DOMRect)
    const setHeight = (h: number) => {
      Object.defineProperty(window, 'innerHeight', { configurable: true, value: h })
      fireEvent(window, new Event('resize'))
    }
    try {
      setHeight(500)
      render(<Harness />)
      fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
      const menu = screen.getByRole('menu')
      expect(menu.style.maxHeight).toBe('192px')
      // 252px of room is still under the 300px cap, not the earlier 192px clamp.
      setHeight(560)
      expect(menu.style.maxHeight).toBe('252px')
    } finally {
      rect.mockRestore()
      style.remove()
      setHeight(768)
    }
  })

  it('closes on Escape and on a click outside', () => {
    render(<Harness />)
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('menu')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Filter' }))
    fireEvent.mouseDown(document.body)
    expect(screen.queryByRole('menu')).toBeNull()
  })
})

describe('menuMaxHeight', () => {
  it('leaves the CSS cap when the room below is larger', () => {
    expect(menuMaxHeight(100, 1000, 600)).toBeNull()
  })

  it('clamps to the room below the button, less the edge margin', () => {
    expect(menuMaxHeight(500, 800, 480)).toBe(292)
  })

  it('never clamps below the floor', () => {
    expect(menuMaxHeight(750, 800, 480)).toBe(160)
  })
})

describe('submenuPosition', () => {
  const viewport = { w: 1000, h: 800 }
  const size = { w: 232, h: 200 }

  it('sits right of the menu, level with its row', () => {
    const pos = submenuPosition(
      { top: 100, left: 300, right: 500 },
      { top: 150, left: 300, right: 500 },
      size,
      viewport,
    )
    expect(pos).toEqual({ left: 506, top: 144 })
  })

  it('flips left when the right side cannot hold it', () => {
    const pos = submenuPosition(
      { top: 100, left: 600, right: 900 },
      { top: 150, left: 600, right: 900 },
      size,
      viewport,
    )
    expect(pos.left).toBe(600 - 6 - 232)
  })

  it('clamps to the edge when neither side fits, and pulls up from the bottom', () => {
    const pos = submenuPosition(
      { top: 0, left: 100, right: 900 },
      { top: 750, left: 100, right: 900 },
      size,
      viewport,
    )
    expect(pos).toEqual({ left: 1000 - 8 - 232, top: 800 - 8 - 200 })
  })
})
```

- [ ] **Step 2: Run the test and confirm it fails**

Run: `pnpm --dir web vitest run src/patterns/FacetFilter.test.tsx`
Expected: FAIL, `Failed to resolve import "./FacetFilter"`.

- [ ] **Step 3: Implement**

```tsx
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { appliedCount, chipValues, facetOptions, type Facet, type FacetSelection } from './facets'

export interface FacetMenu {
  open: boolean
  setOpen: (open: boolean) => void
  openCat: string | null
  setOpenCat: (key: string | null) => void
  /** Opened from a chip: the menu shows that one category and nothing else
      (`.fbar-menu--single`). Closing always drops it. */
  single: boolean
  /** Open the menu with one category's options showing — what a chip does. */
  openAt: (key: string) => void
}

/** The Filter menu's open state, lifted so a chip (which sits outside the
    menu, on the row below the toolbar) can reopen it at its own category —
    `filter_toolbar.js`'s `openCategory(key, true)`. */
export function useFacetMenu(): FacetMenu {
  const [open, setOpenState] = useState(false)
  const [openCat, setOpenCat] = useState<string | null>(null)
  const [single, setSingle] = useState(false)
  return {
    open,
    setOpen: (next) => {
      setOpenState(next)
      // The next opener decides the form: a menu left narrowed would answer
      // the Filter button with one category.
      if (!next) setSingle(false)
    },
    openCat,
    setOpenCat,
    single,
    openAt: (key) => {
      setOpenState(true)
      setOpenCat(key)
      setSingle(true)
    },
  }
}

export interface FacetFilterProps<T> {
  label: string
  facets: Facet<T>[]
  rows: T[]
  selection: FacetSelection
  onChange: (next: FacetSelection) => void
  /** Shared with `FacetChips` via `useFacetMenu`; the menu keeps its own otherwise. */
  menu?: FacetMenu
}

interface Box {
  top: number
  left: number
  right: number
}

const SUBMENU_GAP = 6
const SUBMENU_EDGE = 8

/** Where a category's options go — `filter_toolbar.js`'s `placeSubmenu`.
    `.fbar-cat__pop` is `position: fixed` at 0,0 in the shared stylesheet,
    so it is placed from live rects: right of the menu panel (flipped left,
    then clamped, on collision) and level with its own row, pulled back
    inside the viewport. */
export function submenuPosition(
  host: Box,
  row: Box,
  size: { w: number; h: number },
  viewport: { w: number; h: number },
): { left: number; top: number } {
  let left = host.right + SUBMENU_GAP
  if (left + size.w > viewport.w - SUBMENU_EDGE) {
    const flipped = host.left - SUBMENU_GAP - size.w
    left =
      flipped >= SUBMENU_EDGE ? flipped : Math.max(SUBMENU_EDGE, viewport.w - SUBMENU_EDGE - size.w)
  }
  let top = row.top - 6
  if (top + size.h > viewport.h - SUBMENU_EDGE) top = viewport.h - SUBMENU_EDGE - size.h
  if (top < SUBMENU_EDGE) top = SUBMENU_EDGE
  return { left: Math.round(left), top: Math.round(top) }
}

function placeSubmenu(menu: HTMLElement | null, pop: HTMLElement | null) {
  if (!menu || !pop) return
  const cat = pop.parentElement
  // On a phone the stylesheet makes the options `position: static`, stacked
  // under their row — nothing to place.
  if (!cat || getComputedStyle(pop).position !== 'fixed') {
    pop.style.top = ''
    pop.style.left = ''
    return
  }
  const { left, top } = submenuPosition(
    menu.getBoundingClientRect(),
    cat.getBoundingClientRect(),
    { w: pop.offsetWidth, h: pop.offsetHeight },
    { w: window.innerWidth, h: window.innerHeight },
  )
  pop.style.left = `${left}px`
  pop.style.top = `${top}px`
}

const MENU_EDGE = 8 // kept clear of the viewport's bottom edge
const MENU_FLOOR = 160 // never clamped below: a scrollable stub beats none

/** The menu's inline max-height — `filter_toolbar.js`'s `clampMenuHeight`.
    The stylesheet caps it at 60vh, which says nothing about where it
    starts: a toolbar partway down the page can still push Clear/Done below
    the fold. Returns the room below `top` when that is the smaller limit,
    `null` (leave the CSS cap) otherwise. Only ever reduces the height. */
export function menuMaxHeight(top: number, viewportH: number, cssMax: number): number | null {
  const room = Math.round(viewportH - top - MENU_EDGE)
  return room < cssMax ? Math.max(MENU_FLOOR, room) : null
}

function clampMenu(menu: HTMLElement | null, cssMax: { current: number | null }) {
  if (!menu) return
  // Read the stylesheet's cap once, while no inline value is set: clearing
  // it to re-measure would drop the menu's scrollTop on every scroll tick.
  if (cssMax.current === null) {
    menu.style.maxHeight = '' // an earlier clamp would read back as the cap
    const declared = parseFloat(getComputedStyle(menu).maxHeight)
    cssMax.current = Number.isFinite(declared) ? declared : Infinity
  }
  const h = menuMaxHeight(menu.getBoundingClientRect().top, window.innerHeight, cssMax.current)
  menu.style.maxHeight = h === null ? '' : `${h}px`
}

// Past this many options a category grows its own search field.
const CAT_SEARCH_MIN = 10

interface CatOptionsProps {
  label: string
  options: string[]
  picked: readonly string[]
  onToggle: (value: string) => void
  /** The options changed height; re-place them against the viewport. */
  onFilter: () => void
}

/** One category's options — with `setupCatSearch`'s field when there are
    more than ten. The field narrows the OPTIONS, never the rows; a miss is
    `fbar-menu__opt--miss`, as in the legacy script. Escape with a query
    clears it rather than closing the menu. */
function CatOptions({ label, options, picked, onToggle, onFilter }: CatOptionsProps) {
  const [q, setQ] = useState('')
  const needle = q.trim().toLowerCase()
  const searchable = options.length > CAT_SEARCH_MIN
  const hit = (v: string) => !needle || v.toLowerCase().trim().includes(needle)
  const shown = options.filter(hit).length

  useLayoutEffect(() => {
    onFilter()
  }, [needle, onFilter])

  return (
    <>
      {searchable && (
        <div className="fbar-cat__search">
          <input
            type="search"
            className="fbar-cat__searchinput"
            placeholder="Search…"
            autoComplete="off"
            aria-label={`Search ${label} options`}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape' && q) {
                e.stopPropagation()
                setQ('')
              }
            }}
          />
        </div>
      )}
      {options.map((v) => (
        <label
          className={
            searchable && !hit(v) ? 'fbar-menu__opt fbar-menu__opt--miss' : 'fbar-menu__opt'
          }
          key={v}
        >
          <input type="checkbox" checked={picked.includes(v)} onChange={() => onToggle(v)} />
          <span className="fbar-menu__opt-text">{v}</span>
        </label>
      ))}
      {searchable && (
        <div className="fbar-cat__none" role="status" hidden={shown !== 0}>
          No matches
        </div>
      )}
    </>
  )
}

function toggle(sel: FacetSelection, key: string, value: string): FacetSelection {
  const cur = sel[key] ?? []
  const next = cur.includes(value) ? cur.filter((v) => v !== value) : [...cur, value]
  return { ...sel, [key]: next }
}

function without(sel: FacetSelection, key: string): FacetSelection {
  const rest = { ...sel }
  delete rest[key]
  return rest
}

/** The Filter button and its category menu — `filter_toolbar.js`'s markup,
    so `css/filter_toolbar.css` styles it unchanged. The menu is rendered
    only while open: the legacy one sits in the DOM `hidden`, and the
    structure gate counts neither. */
export function FacetFilter<T>({
  label,
  facets,
  rows,
  selection,
  onChange,
  menu,
}: FacetFilterProps<T>) {
  const own = useFacetMenu()
  const { open, setOpen, openCat, setOpenCat, single } = menu ?? own
  const root = useRef<HTMLDivElement>(null)
  const menuEl = useRef<HTMLDivElement>(null)
  const popEl = useRef<HTMLDivElement>(null)
  const n = appliedCount(selection)

  const cssMax = useRef<number | null>(null)
  const place = useCallback(() => placeSubmenu(menuEl.current, popEl.current), [])

  // Before paint: clamp the menu to the room below its button and place the
  // open category's options; again whenever the page scrolls or resizes
  // under them (capture phase, as the legacy script). The menu's own
  // scrolling re-places only — it cannot move a menu anchored to its button,
  // and re-clamping on it is what fought the reader in the legacy script.
  useLayoutEffect(() => {
    if (!open) return
    const node = menuEl.current
    cssMax.current = null // the viewport may have changed while it was closed
    clampMenu(node, cssMax)
    place()
    const onResize = () => {
      cssMax.current = null // the 60vh cap resolves differently now
      clampMenu(node, cssMax)
      place()
    }
    const onScroll = (e: Event) => {
      if (!(e.target instanceof Node && node?.contains(e.target))) clampMenu(node, cssMax)
      place()
    }
    window.addEventListener('resize', onResize)
    window.addEventListener('scroll', onScroll, true)
    node?.addEventListener('scroll', place)
    return () => {
      window.removeEventListener('resize', onResize)
      window.removeEventListener('scroll', onScroll, true)
      node?.removeEventListener('scroll', place)
    }
  }, [open, openCat, place])

  // A chip edit lands on the category's search field, else its first option,
  // as `openCategory` does.
  useEffect(() => {
    if (open && single) popEl.current?.querySelector('input')?.focus()
  }, [open, single, openCat])

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open, setOpen])

  return (
    <div className="fbar-filter" ref={root}>
      <button
        type="button"
        className={n > 0 ? 'fbar-filter__btn is-active' : 'fbar-filter__btn'}
        aria-haspopup="true"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M4 5h16M7 12h10M10 19h4" />
        </svg>
        Filter
        <span className="fbar-filter__n" hidden={n === 0}>
          {n}
        </span>
      </button>
      {open && (
        <div
          className={
            single ? 'fbar-menu fbar-menu--cats fbar-menu--single' : 'fbar-menu fbar-menu--cats'
          }
          data-single-cat={single ? (openCat ?? undefined) : undefined}
          role="menu"
          aria-label={label}
          ref={menuEl}
        >
          {facets.map((f) => {
            const picked = selection[f.key] ?? []
            const options = facetOptions(rows, f, picked)
            if (options.length === 0) return null
            const catOpen = openCat === f.key
            return (
              <div
                className={single && catOpen ? 'fbar-cat is-single' : 'fbar-cat'}
                data-cat={f.key}
                key={f.key}
              >
                <button
                  type="button"
                  className="fbar-cat__btn"
                  aria-haspopup="true"
                  aria-expanded={catOpen}
                  onClick={() => setOpenCat(catOpen ? null : f.key)}
                >
                  <span className="fbar-cat__label">{f.label}</span>
                  <span className="fbar-cat__end">
                    <span className="fbar-cat__n" hidden={picked.length === 0}>
                      {picked.length}
                    </span>
                    <svg
                      className="fbar-cat__caret"
                      viewBox="0 0 24 24"
                      fill="none"
                      aria-hidden="true"
                    >
                      <path
                        d="m9 6 6 6-6 6"
                        stroke="currentColor"
                        strokeWidth="2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                    </svg>
                  </span>
                </button>
                {catOpen && (
                  <div className="fbar-cat__pop" ref={popEl}>
                    <CatOptions
                      label={f.label}
                      options={options}
                      picked={picked}
                      onToggle={(v) => onChange(toggle(selection, f.key, v))}
                      onFilter={place}
                    />
                  </div>
                )}
              </div>
            )
          })}
          <div className="fbar-menu__foot">
            <button type="button" onClick={() => onChange({})}>
              Clear
            </button>
            <button type="button" onClick={() => setOpen(false)}>
              Done
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

export interface FacetChipsProps<T> {
  facets: Facet<T>[]
  selection: FacetSelection
  onChange: (next: FacetSelection) => void
  /** A chip's label reopens the Filter menu at its category (`FacetMenu.openAt`). */
  onEdit?: (key: string) => void
}

/** One chip per facet with anything applied, then "Clear all". Nothing at
    rest — the legacy row is `hidden` then, so the structure gate sees the same. */
export function FacetChips<T>({ facets, selection, onChange, onEdit }: FacetChipsProps<T>) {
  const applied = facets.filter((f) => (selection[f.key]?.length ?? 0) > 0)
  if (applied.length === 0) return null
  return (
    <div className="fbar-chips">
      {applied.map((f) => {
        const vals = selection[f.key] ?? []
        const full = `${f.label}: ${vals.join(', ')}`
        return (
          <span className="fbar-chip" data-chip={f.key} key={f.key}>
            <button
              type="button"
              className="fbar-chip__edit"
              title={full}
              aria-label={`Edit filter — ${full}`}
              onClick={() => onEdit?.(f.key)}
            >
              <span className="fbar-chip__label">{f.label}:</span>
              <span className="fbar-chip__vals">{chipValues(vals)}</span>
            </button>
            <button
              type="button"
              className="fbar-chip__x"
              aria-label={`Clear ${f.label} filter`}
              onClick={() => onChange(without(selection, f.key))}
            >
              ×
            </button>
          </span>
        )
      })}
      <button type="button" className="fbar-chips__clear" onClick={() => onChange({})}>
        Clear all
      </button>
    </div>
  )
}
```

- [ ] **Step 4: Run the test and confirm it passes**

Run: `pnpm --dir web vitest run src/patterns/FacetFilter.test.tsx`
Expected: PASS, 11 tests.

- [ ] **Step 5: Commit**

```bash
git add web/src/patterns/FacetFilter.tsx web/src/patterns/FacetFilter.test.tsx
git commit -m "Add FacetFilter pattern: Filter menu, chips and Clear all"
```

### Task 3: `IndexSection`, one titled list

**Files:**
- Create: `web/src/patterns/IndexSection.tsx`
- Modify: `web/src/patterns/IndexBody.tsx` (the class hooks and `footer` below)
- Test: `web/src/patterns/IndexSection.test.tsx`

**Interfaces:**
- Consumes: `QueryLike` and `IndexSearch` from `IndexPage.tsx`, `IndexBody` and `IndexBodyProps`, and Tasks 1–2.
- Produces:

```ts
export interface IndexSectionProps<T> {
  /** Extra class on the section, for page CSS keyed on the legacy wrapper
      (e.g. `adp-section`). */
  className?: string
  title: ReactNode
  /** Trailing head readout, e.g. "3 packages" (`.apg-sechead__count`). */
  meta?: ReactNode
  /** Links or buttons in the section head (`.apg-sechead__end`). */
  actions?: ReactNode
  query: QueryLike<T[]>
  search?: IndexSearch<T>
  facets?: {
    label: string
    list: Facet<T>[]
    selection: FacetSelection
    onChange: (s: FacetSelection) => void
  }
  /** Filtered-count readout at the toolbar's end; `countText` from facets.ts. */
  count?: { noun: string }
  /** Toolbar group aria-label, e.g. "Search and filter data packages". */
  toolbarLabel?: string
  /** Replaces the whole toolbar + body when the query returned no rows. */
  empty?: ReactNode
  /** When search or facets match nothing: the header row stays and this
      renders under the table, as the legacy `.adp-noresults`. Without it the
      body's `messages.nothingFound` fills a row inside the table. */
  nothingFound?: ReactNode
  body: Omit<IndexBodyProps<T>, 'rows' | 'state'>
}
```

**Behaviour.**
- A section is always rendered, head included. Legacy shows the head, with its title and actions, even when the list is empty.
- The toolbar and table render only when the query returned rows. On an empty query, `empty` renders in place of the toolbar and the table. That is legacy's `{% if package_cards %}…{% else %}<div class="empty-state">`. Loading and failed states go through `IndexBody`'s messages as today.
- When facets or search leave no rows, the body gets `nothing_found`. This extends `deriveState`: `nothing_found` fires when a search term is set or any facet is applied.
- With `nothingFound` set, that state keeps the header row and renders the message under the table, inside `.data-table-wrap`. This matches the legacy page, which hides the rows and shows `div.adp-noresults` after `</table>`. Without it, the body's `messages.nothingFound` fills a row inside the table, as before.
- `className` joins `index-section`. The page passes `adp-section`, because the extracted CSS keys the container query and toolbar spacing on it (`.adp-section .data-table-wrap`, `.adp-section .fbar`).

**`IndexBody` hooks.** The legacy tables carry their own classes: `adp-table`, a `<colgroup>` of `adp-col--*` (or inline widths), `th.adp-cell--cat` / `th.adp-cell--act` and header `title`s. Page CSS depends on them, including `table-layout: fixed` widths and a container query that hides Category under 900px. `IndexBody` passes them through rather than the page restyling:

```ts
export interface Column<T> {
  // …existing id, header, cell, className
  headClassName?: string
  headTitle?: string
  col?: { className?: string; width?: string }   // any column with one renders the <colgroup>
}
export type ActionsColumn = Pick<Column<unknown>, 'className' | 'headClassName' | 'col'>
// IndexBodyProps<T> gains:
  tableExtraClassName?: string   // joined after tableClassName
  actionsColumn?: ActionsColumn  // the Actions th/td default to 'num' without it
  footer?: ReactNode             // inside .data-table-wrap, after </table>
```

- [ ] **Step 1: Write the failing test**

```tsx
// web/src/patterns/IndexSection.test.tsx
import { fireEvent, render, screen } from '@testing-library/react'
import { useState, type ReactNode } from 'react'
import { describe, expect, it } from 'vitest'
import { IndexSection } from './IndexSection'
import type { FacetSelection } from './facets'

interface Row {
  id: string
  name: string
  shared: string
}
const ok = (data: Row[]) => ({ data, isPending: false, isError: false })
const rows: Row[] = [
  { id: '1', name: 'Revenue', shared: 'Shared' },
  { id: '2', name: 'Churn', shared: 'Not shared' },
]

function Harness({
  data = rows,
  below = false,
  footer,
}: {
  data?: Row[]
  below?: boolean
  footer?: ReactNode
}) {
  const [term, setTerm] = useState('')
  const [sel, setSel] = useState<FacetSelection>({})
  return (
    <IndexSection<Row>
      className="adp-section"
      title="Data Packages"
      actions={<a href="/admin/data-packages/new?from=admin">+ New package</a>}
      query={ok(data)}
      toolbarLabel="Search and filter data packages"
      search={{
        label: 'Search data packages',
        placeholder: 'Search packages…',
        value: term,
        onChange: setTerm,
        matches: (r, t) => r.name.toLowerCase().includes(t.toLowerCase()),
      }}
      facets={{
        label: 'Filter data packages',
        list: [{ key: 'shared', label: 'Sharing', values: (r) => [r.shared] }],
        selection: sel,
        onChange: setSel,
      }}
      count={{ noun: 'package' }}
      nothingFound={
        below ? <div className="adp-noresults">No packages match these filters.</div> : undefined
      }
      empty={
        <div className="empty-state">
          <h3>No Data Packages yet</h3>
        </div>
      }
      body={{
        columns: [
          {
            id: 'name',
            header: 'Package',
            cell: (r) => r.name,
            headClassName: 'adp-cell--pkg',
            col: { className: 'adp-col--pkg' },
          },
        ],
        tableExtraClassName: 'adp-table',
        footer,
        rowKey: (r) => r.id,
        messages: {
          loading: 'Loading…',
          empty: 'None',
          nothingFound: 'No packages match these filters.',
        },
      }}
    />
  )
}

describe('IndexSection', () => {
  it('renders head, toolbar, count and rows', () => {
    render(<Harness />)
    expect(screen.getByRole('heading', { name: 'Data Packages' })).toBeTruthy()
    expect(screen.getByRole('link', { name: '+ New package' })).toBeTruthy()
    expect(screen.getByRole('searchbox', { name: 'Search data packages' })).toBeTruthy()
    expect(screen.getByText('2 packages')).toBeTruthy()
    expect(screen.getByText('Revenue')).toBeTruthy()
  })

  it('narrows by search and counts "V of N"', () => {
    render(<Harness />)
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'rev' } })
    expect(screen.queryByText('Churn')).toBeNull()
    expect(screen.getByText('1 of 2 packages')).toBeTruthy()
  })

  it('shows nothing-found when facets leave no rows', () => {
    render(<Harness data={[rows[0]!]} />)
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzz' } })
    expect(screen.getByText('No packages match these filters.')).toBeTruthy()
  })

  it('keeps the head but swaps toolbar and table for the empty state', () => {
    render(<Harness data={[]} />)
    expect(screen.getByRole('heading', { name: 'Data Packages' })).toBeTruthy()
    expect(screen.getByRole('link', { name: '+ New package' })).toBeTruthy()
    expect(screen.queryByRole('searchbox')).toBeNull()
    expect(screen.getByRole('heading', { name: 'No Data Packages yet' })).toBeTruthy()
  })

  it('puts a nothingFound slot under the table, keeping the header row', () => {
    const { container } = render(<Harness data={[rows[0]!]} below />)
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzz' } })
    const wrap = container.querySelector('.data-table-wrap')!
    expect(wrap.querySelector('table + .adp-noresults')).toBeTruthy()
    expect(wrap.querySelectorAll('tbody tr')).toHaveLength(0)
    expect(screen.getByRole('columnheader', { name: 'Package' })).toBeTruthy()
  })

  it("keeps the body's own footer, and yields it to nothingFound only while that shows", () => {
    const { container } = render(
      <Harness data={[rows[0]!]} below footer={<p className="pkg-foot">Footer</p>} />,
    )
    expect(container.querySelector('.data-table-wrap .pkg-foot')).toBeTruthy()
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzz' } })
    expect(container.querySelector('.pkg-foot')).toBeNull()
    expect(container.querySelector('.adp-noresults')).toBeTruthy()
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: '' } })
    expect(container.querySelector('.pkg-foot')).toBeTruthy()
  })

  it('passes page class hooks through to the section, table, colgroup and headers', () => {
    const { container } = render(<Harness />)
    expect(container.querySelector('section')!.className).toBe('index-section adp-section')
    expect(container.querySelector('table')!.className).toBe('data-table adp-table')
    expect(container.querySelector('colgroup > col.adp-col--pkg')).toBeTruthy()
    expect(container.querySelector('th.adp-cell--pkg')).toBeTruthy()
  })
})
```

- [ ] **Step 2: Run the test and confirm it fails**

Run: `pnpm --dir web vitest run src/patterns/IndexSection.test.tsx`
Expected: FAIL, `Failed to resolve import "./IndexSection"`.

- [ ] **Step 3: Implement**

```tsx
// web/src/patterns/IndexSection.tsx
import type { ReactNode } from 'react'
import { FacetChips, FacetFilter, useFacetMenu } from './FacetFilter'
import { applyFacets, appliedCount, countText, type Facet, type FacetSelection } from './facets'
import { IndexBody, type IndexBodyProps } from './IndexBody'
import type { IndexSearch, QueryLike } from './IndexPage'
import type { ViewState } from './StateView'

export interface IndexSectionProps<T> {
  /** Extra class on the section, for page CSS keyed on the legacy wrapper
      (e.g. `adp-section`). */
  className?: string
  title: ReactNode
  /** Trailing head readout, e.g. "3 packages" (`.apg-sechead__count`). */
  meta?: ReactNode
  /** Links or buttons in the section head (`.apg-sechead__end`). */
  actions?: ReactNode
  query: QueryLike<T[]>
  search?: IndexSearch<T>
  facets?: {
    label: string
    list: Facet<T>[]
    selection: FacetSelection
    onChange: (s: FacetSelection) => void
  }
  /** Filtered-count readout at the toolbar's end; `countText` from facets.ts. */
  count?: { noun: string }
  /** Toolbar group aria-label, e.g. "Search and filter data packages". */
  toolbarLabel?: string
  /** Replaces the whole toolbar + body when the query returned no rows. */
  empty?: ReactNode
  /** When search or facets match nothing: the header row stays and this
      renders under the table, as the legacy `.adp-noresults`. Without it the
      body's `messages.nothingFound` fills a row inside the table. */
  nothingFound?: ReactNode
  body: Omit<IndexBodyProps<T>, 'rows' | 'state'>
}

function sectionState<T>(query: QueryLike<T[]>, rows: T[], narrowed: boolean): ViewState | 'ready' {
  if (query.isPending) return 'loading'
  if (query.isError) return 'failed'
  if ((query.data ?? []).length === 0) return 'empty'
  if (narrowed && rows.length === 0) return 'nothing_found'
  return 'ready'
}

/** One titled list inside an IndexPage: an `.apg-sechead` head, an `.fbar`
    toolbar (search, facets, count), the chip row, and an IndexBody. A page
    with several lists passes several of these to `IndexPage`'s `sections`.
    The head always renders; an empty query swaps the toolbar and table for
    `empty`, as the legacy `{% if … %}…{% else %}<div class="empty-state">`. */
export function IndexSection<T>({
  className,
  title,
  meta,
  actions,
  query,
  search,
  facets,
  count,
  toolbarLabel,
  empty,
  nothingFound,
  body,
}: IndexSectionProps<T>) {
  const menu = useFacetMenu()
  const all = query.data ?? []
  const term = search?.value.trim() ?? ''
  const searched = search && term !== '' ? all.filter((r) => search.matches(r, term)) : all
  const rows = facets ? applyFacets(searched, facets.list, facets.selection) : searched
  const narrowed = term !== '' || (facets ? appliedCount(facets.selection) > 0 : false)
  const state = sectionState(query, rows, narrowed)
  const showEmpty = state === 'empty' && empty !== undefined
  const showToolbar = state === 'ready' || state === 'nothing_found'
  const belowTable = state === 'nothing_found' && nothingFound !== undefined

  return (
    <section className={className ? `index-section ${className}` : 'index-section'}>
      <div className="apg-sechead">
        <h2 className="apg-sechead__title">{title}</h2>
        {meta && <span className="apg-sechead__count">{meta}</span>}
        {actions && <span className="apg-sechead__end">{actions}</span>}
      </div>
      {showEmpty ? (
        empty
      ) : (
        <>
          {showToolbar && (
            <>
              <div className="fbar" role="group" aria-label={toolbarLabel}>
                {search && (
                  <div className="fbar__search" role="search">
                    <svg
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      aria-hidden="true"
                    >
                      <circle cx="11" cy="11" r="7" />
                      <path d="M21 21l-4.3-4.3" />
                    </svg>
                    <input
                      type="search"
                      placeholder={search.placeholder}
                      aria-label={search.label}
                      autoComplete="off"
                      value={search.value}
                      onChange={(e) => search.onChange(e.target.value)}
                    />
                  </div>
                )}
                {facets && (
                  <FacetFilter
                    label={facets.label}
                    facets={facets.list}
                    rows={all}
                    selection={facets.selection}
                    onChange={facets.onChange}
                    menu={menu}
                  />
                )}
                {count && (
                  <span className="fbar__end">
                    <span className="fbar__count">
                      {countText(rows.length, all.length, count.noun)}
                    </span>
                  </span>
                )}
              </div>
              {facets && (
                <FacetChips
                  facets={facets.list}
                  selection={facets.selection}
                  onChange={facets.onChange}
                  onEdit={menu.openAt}
                />
              )}
            </>
          )}
          <IndexBody
            {...body}
            rows={rows}
            state={belowTable ? 'ready' : state}
            footer={belowTable ? nothingFound : body.footer}
          />
        </>
      )}
    </section>
  )
}
```

Before committing, check the legacy section head's markup (title element and class, meta readout) with `sed -n 280,305p app/web/templates/admin_data_packages.html`, and match the tag and classes in `.apg-sechead` exactly. The text records compare by content and not by tag, but `admin_page.css` styles the classes.

- [ ] **Step 4: Run the test and confirm it passes**

Run: `pnpm --dir web vitest run src/patterns/IndexSection.test.tsx`
Expected: PASS, 6 tests.

- [ ] **Step 5: Commit**

```bash
git add web/src/patterns/IndexSection.tsx web/src/patterns/IndexSection.test.tsx web/src/patterns/IndexBody.tsx
git commit -m "Add IndexSection pattern: titled list with toolbar, facets and empty state"
```

### Task 4: `IndexPage` takes `notice` and `sections`

**Files:**
- Modify: `web/src/patterns/IndexPage.tsx`
- Modify: `web/src/patterns/IndexPage.test.tsx` (append only)
- Modify: `web/src/patterns/index.ts`
- Modify: `web/src/patterns/patterns.css`

**Interfaces:**
- Produces:
  - `IndexPageProps<T> = IndexPageBase & (IndexPageSingle<T> | IndexPageSections)`, where:
    - `IndexPageBase = { header; intro?; notice?; children? }`
    - `IndexPageSingle<T> = { query; search?; primaryAction?; body; sections?: never }`
    - `IndexPageSections = { sections: ReactNode; query?: never; search?: never; primaryAction?: never; body?: never }`
  - `index.ts` also exports `IndexSection`, `FacetFilter`, `FacetChips`, `useFacetMenu`, the types `Facet`, `FacetSelection`, `FacetMenu`, `IndexSectionProps` and `ActionsColumn`, and `countText`.

- [ ] **Step 1: Write the failing test** (append to `IndexPage.test.tsx`)

```tsx
describe('IndexPage with sections', () => {
  it('renders the notice before the sections and no page toolbar', () => {
    const { container } = render(
      <IndexPage
        header={{ title: 'Data Packages & Memory Domains' }}
        notice={<div className="apg-strip">2 tables in no package</div>}
        sections={
          <>
            <section className="index-section"><h2>Data Packages</h2></section>
            <section className="index-section"><h2>Memory Domains</h2></section>
          </>
        }
      />,
    )
    // Not a textContent indexOf: the header title contains "Data Packages" too.
    const notice = container.querySelector('.apg-strip')!
    const firstSection = container.querySelector('.index-section')!
    expect(
      notice.compareDocumentPosition(firstSection) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
    expect(container.querySelector('.index-toolbar')).toBeNull()
    expect(screen.getAllByRole('heading', { level: 2 })).toHaveLength(2)
  })

  it('stays in sections mode while sections is undefined', () => {
    const { container } = render(
      <IndexPage header={{ title: 'Data Packages & Memory Domains' }} sections={undefined} />,
    )
    expect(screen.getByRole('heading', { level: 1 })).toBeTruthy()
    expect(container.querySelector('.data-table-wrap')).toBeNull()
  })
})
```

- [ ] **Step 2: Run the test and confirm it fails**

Run: `pnpm --dir web vitest run src/patterns/IndexPage.test.tsx`
Expected: FAIL at typecheck or runtime, because `sections` and `notice` are unknown props or are not rendered.

- [ ] **Step 3: Implement.** Replace the props block and the component body in `IndexPage.tsx`. Leave the other exports as they are.

```tsx
interface IndexPageBase {
  header: PageHeaderProps
  intro?: ReactNode
  /** A page-level strip above the list(s) — e.g. a `Note` warning. */
  notice?: ReactNode
  children?: ReactNode // dialogs (ConfirmAction, the page's edit dialog) and toasts
}

interface IndexPageSingle<T> {
  query: QueryLike<T[]>
  search?: IndexSearch<T>
  primaryAction?: PrimaryAction
  body: Omit<IndexBodyProps<T>, 'rows' | 'state'>
  sections?: never
}

interface IndexPageSections {
  /** One or more `<IndexSection>`s — elements, not an array of props, so each
      section keeps its own row type. */
  sections: ReactNode
  query?: never
  search?: never
  primaryAction?: never
  body?: never
}

export type IndexPageProps<T> = IndexPageBase & (IndexPageSingle<T> | IndexPageSections)

/** The index/list archetype. Single-list mode (the pilot) is a header, an
    optional search-plus-primary-action toolbar and one table; sections mode
    stacks titled `IndexSection`s under one header, for pages that inventory
    more than one kind of thing. */
export function IndexPage<T>(props: IndexPageProps<T>) {
  const { header, intro, notice, children } = props
  return (
    <>
      <div className="index-page">
        <PageHeader {...header} />
        {intro}
        {notice}
        {/* The key, not its value: `sections={undefined}` (a page whose
            sections are still loading) is sections mode, not a single list
            with no query. */}
        {'sections' in props ? props.sections : <SingleList {...(props as IndexPageSingle<T>)} />}
      </div>
      {children}
    </>
  )
}

function SingleList<T>({ query, search, primaryAction, body }: IndexPageSingle<T>) {
  const all = query.data ?? []
  const term = search?.value ?? ''
  const rows = search && term.trim() !== '' ? all.filter((row) => search.matches(row, term)) : all
  const state = deriveState(query, rows, term)
  return (
    <>
      {(search || primaryAction) && (
        <div className="index-toolbar">
          {search && (
            <input
              type="search"
              className="index-toolbar__search"
              placeholder={search.placeholder}
              aria-label={search.label}
              autoComplete="off"
              value={search.value}
              onChange={(e) => search.onChange(e.target.value)}
            />
          )}
          {primaryAction && <PrimaryActionButton action={primaryAction} />}
        </div>
      )}
      <IndexBody {...body} rows={rows} state={state} />
    </>
  )
}
```

Call it as `<SingleList {...(props as IndexPageSingle<T>)} />`, since TypeScript does not narrow a spread of the union on its own. Add the exports to `index.ts`. Add `.index-section + .index-section { margin-top: 28px; }` to `patterns.css`, the legacy `.adp-section` rhythm. The file has no `--ds-space-*` tokens, so the value is literal, like its neighbours.

- [ ] **Step 4: Run the whole pattern suite and confirm it passes**

Run: `pnpm --dir web vitest run src/patterns`
Expected: PASS. The existing `IndexPage.test.tsx` cases pass unedited, which proves the pilot and the package detail page are unaffected. `archetype-guard.test.ts` passes.

- [ ] **Step 5: Re-verify the pages built on `IndexPage`.** The pattern rule requires this.

Run: `pnpm --dir web check`, then `AGNES_GATES_PORT=8103 web/gates/serve.sh start && AGNES_GATES_BASE_URL=http://127.0.0.1:8103 pnpm --dir web gates`.
Expected: `/admin/knowledge-digests` passes the structure, a11y and parity gates unchanged.

- [ ] **Step 6: Docs, changelog and commit.** Add a "Sections and facets" subsection under "Patterns" in `docs/frontend-spa.md`. It gives the prop union and one short example, and says when to use sections: more than one kind of row on one index. Then write the fragment.

```markdown
<!-- changelog.d/spa-index-sections-facets.md -->
### Fixed

- A list's Filter button no longer shows a "0" badge while no filter is applied.

### Internal

- The React `IndexPage` pattern can stack several titled lists (`IndexSection`), each with its own search, faceted filter, chips and count, under one page header, plus a page-level notice. Single-list pages are unchanged. A section can show its no-results message under the table, and a table can carry the page's own column classes.
```

```bash
git add web/src/patterns app/web/static/css/filter_toolbar.css docs/frontend-spa.md changelog.d/spa-index-sections-facets.md
git commit -m "IndexPage: sections mode and page-level notice"
```

Open PR 1 as ready. The PR body cites this plan's Decision section and the survey table.

---

# PR 1b: the section tab strip

The legacy index renders the Data section's tab strip (Sources → Tables → Data packages, then Semantic sources) between its hero and the warning strip: `{% include "_admin_tabs.html" %}` at the top of `{% block page %}` in `admin_data_packages.html`. The SPA admin shell renders no tabs. `spa_shell_admin.html` fills `admin_content` with the mount, the portal, the bootstrap and the asset tags only. Without this PR the flip drops three navigation links, and the structure gate fails on them, since `.admin-main` is the root both twins are compared under.

The shell cannot simply include `_admin_tabs.html` above `#agnes-spa`. The strip sits *under* the hero, and on a SPA page the hero is React's `PageHeader`. It cannot be on for every SPA route either. `admin_package_detail.html` leaves it out on purpose ("NO TAB STRIP", its header comment: the strip is a lateral move between lenses, wrong one level below them), and `resolve_section_tabs` returns the four tabs for the detail path all the same. So the tabs are an opt-in on the route entry. The server resolves them, the bootstrap carries them, and a small pattern renders the same markup.

This is a pattern change plus a shell change, so it is its own PR. It touches `IndexPage.tsx`, as PR 1 does, so branch it from `main` after PR 1 merges. It must merge before PR 2's flip (Task 9). PR 2's Tasks 5–7 do not depend on it.

### Task 4b: Section tabs from the route entry

**Files:**
- Modify: `app/web/spa.py`: `SpaRoute.section_tabs`, `_ROUTE_KEYS`, the parser, `_route_entry`
- Modify: `tests/test_spa_shell.py`
- Modify: `web/src/bootstrap.ts`: the route entry's `section_tabs`
- Create: `web/src/patterns/SectionTabs.tsx`
- Create: `web/src/patterns/SectionTabs.test.tsx`
- Modify: `web/src/patterns/IndexPage.tsx`, `IndexPage.test.tsx`: a `tabs` slot
- Modify: `web/src/patterns/index.ts`
- Modify: `docs/frontend-spa.md`: the route-entry table and the `IndexPage` section
- Create: `changelog.d/spa-section-tabs.md` (Internal)

**Interfaces:**
- Produces:
  - `web/spa-routes.json` entry key `"section_tabs": true` (bool, default false).
  - Bootstrap route entry `section_tabs?: { label: string; href: string; active: boolean; chain?: boolean }[]`, present only on an opted-in entry and resolved from that entry's own path, so a client-side navigation between SPA routes still has the right strip.
  - `SectionTabs({ items })` and the `SectionTab` type, exported from `web/src/patterns`.
  - `sectionTabsFor(bootstrap: Bootstrap, path: string): SectionTab[]` in `web/src/bootstrap.ts`, `[]` when the entry is absent or has not opted in.
  - `IndexPageProps.tabs?: ReactNode`, rendered directly after `PageHeader`.

- [ ] **Step 1: Write the failing server tests** in `tests/test_spa_shell.py`, next to the existing parser cases:

```python
def test_route_entry_carries_section_tabs_only_when_opted_in():
    index = spa.SpaRoute(path="/admin/data-packages", spa=True, section_tabs=True)
    detail = spa.SpaRoute(path="/admin/data-packages/{package_id}", spa=True, entity="data_package")
    boot = spa.build_bootstrap({"id": "u1"}, "tok", index, [index, detail])
    by_path = {r["path"]: r for r in boot["routes"]}
    tabs = by_path["/admin/data-packages"]["section_tabs"]
    assert [t["label"] for t in tabs] == ["Sources", "Tables", "Data packages", "Semantic sources"]
    assert [t["active"] for t in tabs] == [False, False, True, False]
    assert [bool(t.get("chain")) for t in tabs] == [True, True, True, False]
    # The detail page leaves the strip out on purpose (admin_package_detail.html).
    assert "section_tabs" not in by_path["/admin/data-packages/{package_id}"]
```

Add `({"path": "/x", "spa": True, "section_tabs": "yes"}, "section_tabs must be bool")` to the parametrized bad-entry cases. Match the message format the `stylesheets` cases use. Check the labels against `ADMIN_NAV_SECTIONS` in `app/web/admin_nav.py` before running; they are the tabs' `label` values.

- [ ] **Step 2: Run them and confirm they fail.** Run `.venv/bin/pytest tests/test_spa_shell.py -q`. It fails: `SpaRoute` has no `section_tabs`.

- [ ] **Step 3: Implement the server side.** Add `section_tabs: bool = False` to `SpaRoute` and `"section_tabs"` to `_ROUTE_KEYS`. Parse it with `_typed(raw, "section_tabs", bool, False, where)`. Then, in `_route_entry`:

```python
    if route.section_tabs:
        # The strip `_admin_tabs.html` renders on the Jinja twin, resolved for
        # this entry's own path. Opt-in, because a page below the lenses (a
        # package's detail) leaves the strip out on purpose.
        entry["section_tabs"] = resolve_section_tabs(route.path)
```

Import `resolve_section_tabs` from `app.web.admin_nav`. The query string is not passed. Only a lens tab reads it, and no opted-in path has one; the Access section, which does, is not a SPA route. Run the tests again: PASS.

- [ ] **Step 4: Write the failing pattern test.**

```tsx
// web/src/patterns/SectionTabs.test.tsx
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SectionTabs } from './SectionTabs'

const DATA = [
  { label: 'Sources', href: '/admin/data-sources', active: false, chain: true },
  { label: 'Tables', href: '/admin/tables', active: false, chain: true },
  { label: 'Data packages', href: '/admin/data-packages', active: true, chain: true },
  { label: 'Semantic sources', href: '/admin/semantic-sources', active: false },
]

describe('SectionTabs', () => {
  it('renders nothing without tabs, as _admin_tabs.html does', () => {
    const { container } = render(<SectionTabs items={[]} />)
    expect(container.innerHTML).toBe('')
  })

  it('draws the flow variant: arrows between chain members, a break before the rest', () => {
    const { container } = render(<SectionTabs items={DATA} />)
    const nav = container.querySelector('.admin-tabs > nav.tab-strip.tab-flow')!
    expect(nav.getAttribute('aria-label')).toBe('Section')
    expect(nav.querySelectorAll('.tab-flow__arrow')).toHaveLength(2)
    expect(nav.querySelectorAll('.tab-flow__break')).toHaveLength(1)
    const active = screen.getByRole('tab', { name: 'Data packages' })
    expect(active.className).toBe('tab-strip__item tab-flow__item is-active')
    expect(active.getAttribute('aria-selected')).toBe('true')
    expect(active.getAttribute('href')).toBe('/admin/data-packages')
  })

  it('draws the plain ds.tabs strip when no tab is a chain member', () => {
    const { container } = render(
      <SectionTabs items={DATA.map(({ chain: _c, ...t }) => t)} />,
    )
    expect(container.querySelector('nav')!.className).toBe('tab-strip')
    expect(container.querySelector('.tab-flow__arrow')).toBeNull()
    expect(screen.getByRole('tab', { name: 'Tables' }).className).toBe('tab-strip__item')
  })
})
```

Copy `DATA`'s hrefs from `ADMIN_NAV_SECTIONS` before running. In `IndexPage.test.tsx`, add one case: with `tabs={<SectionTabs items={DATA} />}` the `.admin-tabs` element is the next sibling of `section.page-header`. `admin_page.css` keys the header's bottom padding on `.page-header--plain:has(+ .admin-tabs)`, so the adjacency is what keeps the spacing.

- [ ] **Step 5: Run it and confirm it fails.** Run `pnpm --dir web vitest run src/patterns/SectionTabs.test.tsx src/patterns/IndexPage.test.tsx`.

- [ ] **Step 6: Implement the pattern.** The markup is `_admin_tabs.html`'s, element for element: the flow branch when any tab has `chain`, `ds.tabs` otherwise.

```tsx
// web/src/patterns/SectionTabs.tsx
import { Fragment } from 'react'

export interface SectionTab {
  label: string
  href: string
  active: boolean
  /** A stage of the section's pipeline; arrows run between these. */
  chain?: boolean
}

/** The admin section's tab strip, as `app/web/templates/_admin_tabs.html`
    renders it. The server resolves the tabs (`resolve_section_tabs`) and the
    bootstrap carries them; nothing here decides which tab is active. */
export function SectionTabs({ items }: { items: readonly SectionTab[] }) {
  if (items.length === 0) return null
  const flow = items.some((t) => t.chain)
  return (
    <div className="admin-tabs">
      <nav className={flow ? 'tab-strip tab-flow' : 'tab-strip'} role="tablist" aria-label="Section">
        {items.map((t, i) => {
          const prev = items[i - 1]
          return (
            <Fragment key={t.href}>
              {flow && prev && t.chain && (
                <span className="tab-flow__arrow" aria-hidden="true">
                  →
                </span>
              )}
              {flow && prev && !t.chain && prev.chain && (
                <span className="tab-flow__break" aria-hidden="true" />
              )}
              <a
                className={`tab-strip__item${flow ? ' tab-flow__item' : ''}${t.active ? ' is-active' : ''}`}
                href={t.href}
                role="tab"
                aria-selected={t.active ? 'true' : 'false'}
              >
                {t.label}
              </a>
            </Fragment>
          )
        })}
      </nav>
    </div>
  )
}
```

The tabs are plain `<a href>`s, not router links, because their targets are Jinja pages. In `IndexPage.tsx`, add `tabs?: ReactNode` to both arms of the props union and render `{tabs}` directly after `<PageHeader {...header} />` in both modes. In `web/src/bootstrap.ts`, add `section_tabs: z.array(z.object({ label: z.string(), href: z.string(), active: z.boolean(), chain: z.boolean().optional() })).optional()` to the route-entry object, and:

```ts
export function sectionTabsFor(bootstrap: Bootstrap, path: string): SectionTab[] {
  return bootstrap.routes.find((r) => r.path === path)?.section_tabs ?? []
}
```

Export `SectionTabs` and `SectionTab` from `web/src/patterns/index.ts`. Run the tests again: PASS.

- [ ] **Step 7: Re-verify the pages built on `IndexPage`.** Run `pnpm --dir web check`, then the gates. `/admin/knowledge-digests` passes unchanged: its entry does not opt in, and `tabs` is optional.

- [ ] **Step 8: Docs, changelog and commit.** In `docs/frontend-spa.md`, add `section_tabs` to the route-entry fields in the Layout table, and add one sentence to the `IndexPage` section: `tabs` takes a `SectionTabs` fed by `sectionTabsFor(bootstrap, path)`, for a page whose Jinja twin includes `_admin_tabs.html`; a page below its section's lenses does not opt in.

```markdown
<!-- changelog.d/spa-section-tabs.md -->
### Internal

- A React admin page can render its section's tab strip, resolved by the server from the page's route entry (`"section_tabs": true`) exactly as the Jinja page's `_admin_tabs.html` does.
```

```bash
git add app/web/spa.py tests/test_spa_shell.py web/src/bootstrap.ts web/src/patterns docs/frontend-spa.md changelog.d/spa-section-tabs.md
git commit -m "SPA shell: section tab strip from the route entry"
```

Open PR 1b as ready.

---

# PR 2: `/admin/data-packages` on React

Branch from `main` once PR 1 has merged. **Do not stack it on PR 1's branch.** The gate #2 measurement of the previous page found that stacking was the dominant cost: #2942 carried 11 merge commits, 9 of them re-syncing its prerequisite branches, while the median `app/web/` PR carries none. PR 1 is small and lands in hours, so waiting for it is cheaper than keeping a stack in sync. Tasks 5–7 touch no pattern file, so they can be built while PR 1 is in review and rebased onto `main` once before PR 2 opens.

### Task 5: The read model and `GET /api/admin/data-packages/overview`

**Files:**
- Create: `app/services/data_packages_overview.py`
- Modify: `app/web/router.py`, `admin_data_packages` (about lines 8347–8497)
- Modify: `app/api/data_packages.py`
- Modify: `src/audit_posture.py`
- Modify: `tests/test_documentation_api_triple_surface.py`
- Modify: `tests/db_pg/test_endpoints_smoke.py`
- Test: `tests/test_api_data_packages_overview.py`

**Interfaces:**
- Produces:

```python
class OverviewShare(BaseModel):
    grant_id: str
    group_id: str
    group_name: str
    requirement: Literal["required", "available"]

class OverviewPackage(BaseModel):
    id: str
    name: str
    description: str          # the stored text, or the card's fallback
    category: str | None = None
    table_count: int
    source_types: list[str]
    drilldown_url: str
    sharing: list[OverviewShare]

class OverviewDomain(BaseModel):
    id: str
    name: str
    description: str          # the stored text, or the card's fallback
    items_count: int
    required_count: int
    drilldown_url: str
    sharing: list[OverviewShare]

class OverviewTable(BaseModel):
    id: str
    name: str

class DataPackagesOverview(BaseModel):
    packages: list[OverviewPackage]      # sorted by name
    domains: list[OverviewDomain]        # sorted by name
    unpackaged_tables: list[OverviewTable]  # sorted by name

def package_description(description: str | None, table_count: int) -> str: ...
def domain_description(description: str | None, name: str) -> str: ...
def build_data_packages_overview(conn, user: dict) -> DataPackagesOverview: ...
```

**Rules.**
- Move the handler's body into `build_data_packages_overview` verbatim. That means the same repository calls, the same `browse_admin` calls, the same `try/except` with `logger.warning` fallbacks and the same sort keys.
- The handler then maps the model back onto the template's existing context keys (`package_cards`, `domain_cards`, `pkg_sharing`, `dom_sharing`, `unpackaged_tables`). The template needs no change except in Task 6.
- `_data_package_entry_dict` and `_memory_domain_entry_dict` stay in the router. The service reads `e.id`, `e.name`, `e.description` and `e.category` off the resolver entries directly. In the handler, the cards still pass through the adapters, so no key the template reads can go missing. Run `grep -n "entry\.\w*" app/web/templates/admin_data_packages.html` to confirm the set.
- **The description fallback has one owner.** A card with no stored description shows a generated sentence: `_data_package_entry_dict` writes "N tables. Keep a local copy so `agnes pull` syncs the data to your workspace." and `_memory_domain_entry_dict` writes "Curated knowledge for the X domain.". Lift both strings into `package_description` and `domain_description` in the service, make the two router adapters call them, and have the service fill `description` with them. The API then returns exactly what the Jinja card prints, and the React page never re-types the wording. Copy the strings from the adapters, not from here, if they differ.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_api_data_packages_overview.py
from fastapi.testclient import TestClient


def _seed(client, admin_headers):
    r = client.post(
        "/api/admin/data-packages",
        json={"name": "Revenue", "description": "Money in", "category": "Finance"},
        headers=admin_headers,
    )
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


def test_overview_lists_packages_domains_and_unpackaged(seeded_client):
    client, headers = seeded_client.client, seeded_client.admin_headers
    pkg_id = _seed(client, headers)
    r = client.get("/api/admin/data-packages/overview", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"packages", "domains", "unpackaged_tables"}
    pkg = next(p for p in body["packages"] if p["id"] == pkg_id)
    assert pkg["name"] == "Revenue"
    assert pkg["category"] == "Finance"
    assert pkg["table_count"] == 0
    assert pkg["drilldown_url"] == f"/admin/data-packages/{pkg_id}"
    assert pkg["sharing"] == []


def test_overview_fills_an_empty_description_as_the_card_does(seeded_client):
    client, headers = seeded_client.client, seeded_client.admin_headers
    r = client.post("/api/admin/data-packages", json={"name": "Bare"}, headers=headers)
    assert r.status_code in (200, 201), r.text
    pkg_id = r.json()["id"]
    body = client.get("/api/admin/data-packages/overview", headers=headers).json()
    pkg = next(p for p in body["packages"] if p["id"] == pkg_id)
    assert pkg["description"] == (
        "0 tables. Keep a local copy so `agnes pull` syncs the data to your workspace."
    )


def test_domain_description_falls_back_to_the_card_sentence():
    from app.services.data_packages_overview import domain_description, package_description

    assert domain_description(None, "Sales") == "Curated knowledge for the Sales domain."
    assert domain_description("Own text", "Sales") == "Own text"
    assert package_description("", 1).startswith("1 table. ")


def test_overview_is_admin_only(seeded_client):
    r = seeded_client.client.get(
        "/api/admin/data-packages/overview", headers=seeded_client.analyst_headers
    )
    assert r.status_code == 403


def test_overview_does_not_shadow_package_detail(seeded_client):
    client, headers = seeded_client.client, seeded_client.admin_headers
    pkg_id = _seed(client, headers)
    assert client.get(f"/api/admin/data-packages/{pkg_id}", headers=headers).status_code == 200


def test_page_and_api_agree(seeded_client):
    """The Jinja twin renders from the same model: every package name the API
    returns appears on /_legacy/admin/data-packages."""
    client, headers = seeded_client.client, seeded_client.admin_headers
    _seed(client, headers)
    names = [p["name"] for p in client.get("/api/admin/data-packages/overview", headers=headers).json()["packages"]]
    html = client.get("/_legacy/admin/data-packages", headers=headers).text
    for n in names:
        assert n in html
```

Adapt the fixture to the one C's `tests/test_api_package_overview.py` uses. Copy its fixture block verbatim (`grep -n "def \|fixture" tests/test_api_package_overview.py` once C is on `main`), and replace `seeded_client.*` accordingly. It is built on `seeded_app` with the admin and analyst tokens. Until the flip in Task 9, `/_legacy/admin/data-packages` does not exist, so `test_page_and_api_agree` uses `/admin/data-packages` in this task. Task 9 changes it to `/_legacy`.

- [ ] **Step 2: Run the test and confirm it fails**

Run: `.venv/bin/pytest tests/test_api_data_packages_overview.py -q`
Expected: FAIL. `/overview` resolves as `/{pkg_id}` with `pkg_id="overview"` and answers 404.

- [ ] **Step 3: Implement the service** by moving the handler body. Put the models above in `app/services/data_packages_overview.py`, then:

```python
def package_description(description: str | None, table_count: int) -> str:
    """The package card's text: the stored description, or the sentence the
    card has always shown for an empty one. The router adapter calls this too."""
    return description or (
        f"{table_count} table{'s' if table_count != 1 else ''}. "
        "Keep a local copy so `agnes pull` syncs the data to your workspace."
    )


def domain_description(description: str | None, name: str) -> str:
    """The memory-domain card's text, with the same fallback as the card."""
    return description or f"Curated knowledge for the {name} domain."


def build_data_packages_overview(conn, user: dict) -> DataPackagesOverview:
    """Every Data Package + Memory Domain on the instance, regardless of the
    admin's own grants — the audit inventory `/admin/data-packages` renders.

    Lifted verbatim out of the Jinja handler ``admin_data_packages``
    (``app/web/router.py``): same repository calls, same warn-and-continue
    fallbacks, same ordering. Both twins render from this, so they cannot
    drift."""
    from app.resource_types import ResourceType
    from app.services.stack_resolver import StackResolver
    from src.repositories import (
        data_packages_repo,
        memory_domains_repo,
        resource_grants_repo,
        table_registry_repo,
    )

    resolver = StackResolver(conn)
    pkg_repo = data_packages_repo()
    domains_repo = memory_domains_repo()
    # … the handler's body from "registry_types: dict[str, str] = {}" through
    # the unpackaged-tables loop, unchanged, then:
    return DataPackagesOverview(
        packages=[
            OverviewPackage(
                id=e.id,
                name=e.name or "",
                description=package_description(
                    e.description, pkg_meta.get(e.id, {}).get("table_count", 0)
                ),
                category=getattr(e, "category", None),
                table_count=pkg_meta.get(e.id, {}).get("table_count", 0),
                source_types=pkg_meta.get(e.id, {}).get("source_types", []),
                drilldown_url=f"/admin/data-packages/{e.id}",
                sharing=[OverviewShare(**s) for s in pkg_sharing.get(e.id, [])],
            )
            for e in pkg_entries
        ],
        domains=[
            OverviewDomain(
                id=e.id,
                name=e.name or "",
                description=domain_description(e.description, e.name or ""),
                items_count=dom_meta.get(e.id, {}).get("items_count", 0),
                required_count=dom_meta.get(e.id, {}).get("required_count", 0),
                drilldown_url=(
                    f"/memory/d/{dom_meta[e.id]['slug']}"
                    if dom_meta.get(e.id, {}).get("slug")
                    else f"/corporate-memory#{e.id}"
                ),
                sharing=[OverviewShare(**s) for s in dom_sharing.get(e.id, [])],
            )
            for e in domain_entries
        ],
        unpackaged_tables=[OverviewTable(**t) for t in unpackaged_tables],
    )
```

The "unchanged" span is copied, not rewritten. Before writing the constructor, check the import path of each repository factory in the router's imports (`grep -n "data_packages_repo\|memory_domains_repo\|resource_grants_repo\|table_registry_repo" app/web/router.py | head -4`), and check where `category` lives on a resolver entry (`grep -n "category" app/services/stack_resolver.py`).

Then add the API route before `@router.get("/{pkg_id}")` in `app/api/data_packages.py`:

```python
@router.get("/overview", response_model=DataPackagesOverview)
def data_packages_overview(
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> DataPackagesOverview:
    """The admin inventory `/admin/data-packages` renders — both twins read it."""
    return build_data_packages_overview(conn, user)
```

Use the `_get_db` dependency the file's other routes already use (`grep -n "Depends(" app/api/data_packages.py | head`). In the Jinja handler, replace the moved body with a call to the service, and map the result back to the five context keys. Package cards still go through `_data_package_entry_dict`, fed from the matching resolver entries, so every template key keeps its value.

Declare the posture in `src/audit_posture.py` next to the `/{pkg_id}/overview` entry C added, with the same exempt reason (a read of admin inventory). Add the path to the REST-only reasons in `tests/test_documentation_api_triple_surface.py`, reusing the reason constant C's overview route uses. Then run `make update-openapi-snapshot`, restore `info.version` to `1.3.0` in the snapshot, and run `pnpm --dir web gen:api`.

**Smoke coverage on both backends.** The new route is a new endpoint, so the sync-map's smoke row applies. `tests/test_api_data_packages_overview.py` runs on DuckDB only. The Postgres path is the one that differs, because grants and memory domains are read through different repositories there. Extend the existing `TestDataPackageOverviewSmoke` class in `tests/db_pg/test_endpoints_smoke.py` rather than adding a class:

```python
    COVERED_ROUTES = {
        "GET /api/admin/data-packages/{pkg_id}/overview",
        "GET /api/admin/data-packages/overview",
    }

    def test_index_overview_lists_a_shared_package(self, seeded_app_both):
        s = seeded_app_both
        client = s["client"]
        headers = _admin_headers(s)
        pkg = client.post(
            "/api/admin/data-packages", json={"name": "Index Smoke", "slug": "index-smoke"}, headers=headers
        )
        assert pkg.status_code == 201, pkg.text
        grp = client.post("/api/admin/groups", json={"name": "IndexSmokeGroup"}, headers=headers)
        assert grp.status_code == 201, grp.text
        rg = client.post(
            "/api/admin/grants",
            json={"group_id": grp.json()["id"], "resource_type": "data_package", "resource_id": pkg.json()["id"]},
            headers=headers,
        )
        assert rg.status_code in (200, 201), rg.text

        r = client.get("/api/admin/data-packages/overview", headers=headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert set(body) == {"packages", "domains", "unpackaged_tables"}
        row = next(p for p in body["packages"] if p["id"] == pkg.json()["id"])
        assert [sh["group_name"] for sh in row["sharing"]] == ["IndexSmokeGroup"]
        assert client.get("/api/admin/data-packages/overview", headers=_analyst_headers(s)).status_code == 403
```

Take the grant body from the existing `test_overview_with_a_synced_table_and_a_member_who_pulled` in the same class; if it passes `requirement`, pass it here too.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `.venv/bin/pytest tests/test_api_data_packages_overview.py tests/test_web_admin_data_packages*.py tests/test_audit_read_posture.py tests/test_documentation_api_triple_surface.py -q` and, with Postgres available, `.venv/bin/pytest tests/db_pg/test_endpoints_smoke.py -k "DataPackageOverview" -q`
Expected: PASS. The existing Jinja page tests pass unchanged, which proves the lift kept behaviour.

- [ ] **Step 5: Commit**

```bash
git add app/services/data_packages_overview.py app/web/router.py app/api/data_packages.py src/audit_posture.py tests/ docs/openapi* web/src/api
git commit -m "Add data-packages overview read model; the Jinja page renders from it"
```

### Task 6: Move the page CSS to a shared sheet

**Files:**
- Create: `app/web/static/css/admin_data_packages.css`
- Modify: `app/web/templates/admin_data_packages.html` (the `head_extra` `<style>` block)

- [ ] **Step 1:** Move the contents of the `<style>` block in `{% block head_extra %}` (lines 45–about 290) into `admin_data_packages.css` unchanged. Replace the block with `<link rel="stylesheet" href="{{ static_url('css/admin_data_packages.css') }}">`, placed after the existing `filter_toolbar.css` link.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_design_system_contract.py tests/test_web_admin_data_packages*.py -q` and `AGNES_GATES_PORT=8103 web/gates/serve.sh start && AGNES_GATES_BASE_URL=http://127.0.0.1:8103 pnpm --dir web gates --grep "admin/data-packages$"`.
  Expected: PASS. The pixel parity on the Jinja page is unchanged.
- [ ] **Step 3:** Commit: `git commit -am "Move admin data-packages page CSS to its own sheet"`.

### Task 7: Feature module: types, API, columns and facets

**Files:**
- Create: `web/src/features/data-packages-index/types.ts`
- Create: `web/src/features/data-packages-index/api.ts`
- Create: `web/src/features/data-packages-index/columns.tsx`
- Create: `web/src/features/data-packages-index/facets.ts`
- Test: `web/src/features/data-packages-index/columns.test.tsx`

**Interfaces:**
- Consumes:
  - the generated `components['schemas']['DataPackagesOverview']` from `web/src/api` (produced by `gen:api` in Task 5);
  - `Column` and `Facet` from `../../patterns`.
- Produces:
  - `overviewApi(api).get(): Promise<DataPackagesOverview>`
  - `PACKAGE_COLUMNS: Column<OverviewPackage>[]` and `DOMAIN_COLUMNS: Column<OverviewDomain>[]`
  - `packageRowActions(row): ReactNode` and `PACKAGE_ACTIONS_COLUMN: ActionsColumn`
  - `PACKAGE_FACETS: Facet<OverviewPackage>[]` and `DOMAIN_FACETS: Facet<OverviewDomain>[]`
  - `matchesPackage(row, term)` and `matchesDomain(row, term)`
  - `shareReadout(shares): ReactNode`

**Legacy markup to reproduce** (`admin_data_packages.html`, lines 400–540):
- **Package cell.** A link to `drilldown_url` with the `.adp-row__glyph--data` svg, `<b>{name}</b>` and an optional `.adp-row__desc`.
- **Tables cell.**
  - At 0 tables: `<a class="adp-chip adp-chip--warn" href="/admin/tables?assign_to={id}" title="This package carries no tables — nothing is delivered until it does">` with the warning svg and `None`.
  - Otherwise: `<span class="adp-num">{n}</span>`.
- **Category cell.** Read the template's `adp-cell--cat` cell for the empty-category glyph, which is an em dash or blank.
- **Shared with.** The `share_readout` macro: one group is named, several read `N groups`, none reads `Not shared`. Copy the macro's exact text and `title`s from the template (`grep -n "macro share_readout" -A30 app/web/templates/admin_data_packages.html`).
- **Actions.** `<a class="btn btn-secondary btn-sm" href="/admin/data-packages/{id}/edit?from=admin">Edit</a>`. Check the classes in the template.
- **Table hooks.** Each column carries the legacy classes through the `IndexBody` hooks from Task 3, because `admin_data_packages.css` keys widths and the Category hide on them:
  - packages: `col: { className: 'adp-col--pkg' | 'adp-col--tables' | 'adp-col--cat' | 'adp-col--shared' }`; Category also gets `className` and `headClassName` `adp-cell--cat`;
  - `PACKAGE_ACTIONS_COLUMN = { className: 'adp-cell--act', headClassName: 'adp-cell--act', col: { className: 'adp-col--act' } }`;
  - domains: `col: { width: '52%' | '14%' | '34%' }`, the template's inline widths;
  - `headTitle` on Tables (`Tables assigned to this package — a package with none delivers nothing`), Items (`Memory items in this domain — a domain with none delivers nothing`) and both Shared with headers (`Groups this package is granted to, and what it does in their workspace`, `Groups this domain is granted to, …`), copied from the template.
- **Domains.** The same shape, with the memory glyph. The Items cell shows `<span class="adp-chip adp-chip--warn" title="This domain holds no memory items yet"><span>None</span></span>` when empty, and there is no actions column.

**Facets:**
- `shared`: `[shares.length ? 'Shared' : 'Not shared']`.
- `contents`: `['Has tables' | 'Empty']` for packages, `['Has items' | 'Empty']` for domains.
- `tier`: multi, the unique sorted set of `requirement` mapped `required → 'Automatic'` and `available → 'Optional'`, empty when unshared.
- `cat`: packages only, `[category]` or `[]`.

The search term matches the lowercased `name + ' ' + description + ' ' + category`. That is `data-search`. `description` here is the API value, which already carries the fallback sentence for an empty stored description (Task 5), exactly as the legacy `data-search` attribute is built from the adapter's value. So searching "keep a local copy" finds the same undescribed packages on both twins.

- [ ] **Step 1: Write the failing test**

```tsx
// web/src/features/data-packages-index/columns.test.tsx
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import {
  DOMAIN_COLUMNS, PACKAGE_ACTIONS_COLUMN, PACKAGE_COLUMNS, PACKAGE_FACETS, matchesPackage, shareReadout,
} from './columns'
import type { OverviewPackage } from './types'

const base: OverviewPackage = {
  id: 'pkg_0123456789ab', name: 'Revenue', description: 'Money in', category: 'Finance',
  table_count: 0, source_types: [], drilldown_url: '/admin/data-packages/pkg_0123456789ab', sharing: [],
}
const cell = (id: string, row: OverviewPackage) => {
  const col = PACKAGE_COLUMNS.find((c) => c.id === id)!
  return render(<table><tbody><tr><td>{col.cell(row)}</td></tr></tbody></table>)
}
const facet = (key: string) => PACKAGE_FACETS.find((f) => f.key === key)!

describe('package columns', () => {
  it('links an empty package to table assignment', () => {
    cell('tables', base)
    expect(screen.getByRole('link', { name: /None/ }).getAttribute('href')).toBe('/admin/tables?assign_to=pkg_0123456789ab')
  })
  it('shows the count otherwise', () => {
    cell('tables', { ...base, table_count: 4 })
    expect(screen.getByText('4')).toBeTruthy()
  })
})

describe('table hooks', () => {
  it('carries the legacy column classes and header titles', () => {
    const by = (id: string) => PACKAGE_COLUMNS.find((c) => c.id === id)!
    expect(PACKAGE_COLUMNS.map((c) => c.col?.className)).toEqual([
      'adp-col--pkg', 'adp-col--tables', 'adp-col--cat', 'adp-col--shared',
    ])
    expect(by('cat').headClassName).toBe('adp-cell--cat')
    expect(by('cat').className).toBe('adp-cell--cat')
    expect(by('tables').headTitle).toBe('Tables assigned to this package — a package with none delivers nothing')
    expect(PACKAGE_ACTIONS_COLUMN).toEqual({
      className: 'adp-cell--act', headClassName: 'adp-cell--act', col: { className: 'adp-col--act' },
    })
    expect(DOMAIN_COLUMNS.map((c) => c.col?.width)).toEqual(['52%', '14%', '34%'])
  })
})

describe('share readout', () => {
  it('names one group, counts several, says Not shared for none', () => {
    const s = (n: string, r: 'required' | 'available' = 'available') => ({ grant_id: n, group_id: n, group_name: n, requirement: r })
    expect(render(<>{shareReadout([])}</>).container.textContent).toContain('Not shared')
    expect(render(<>{shareReadout([s('Finance')])}</>).container.textContent).toContain('Finance')
    expect(render(<>{shareReadout([s('a'), s('b')])}</>).container.textContent).toContain('2 groups')
  })
})

describe('package facets', () => {
  it('derives sharing, contents, tier set and category', () => {
    const row = { ...base, sharing: [
      { grant_id: '1', group_id: 'g1', group_name: 'A', requirement: 'required' as const },
      { grant_id: '2', group_id: 'g2', group_name: 'B', requirement: 'available' as const },
    ] }
    expect(facet('shared').values(row)).toEqual(['Shared'])
    expect(facet('contents').values(base)).toEqual(['Empty'])
    expect(facet('tier').values(row)).toEqual(['Automatic', 'Optional'])
    expect(facet('tier').values(base)).toEqual([])
    expect(facet('cat').values({ ...base, category: null })).toEqual([])
  })
  it('searches name, description and category', () => {
    expect(matchesPackage(base, 'money')).toBe(true)
    expect(matchesPackage(base, 'finance')).toBe(true)
    expect(matchesPackage(base, 'churn')).toBe(false)
  })
})
```

- [ ] **Step 2: Run the test and confirm it fails**

Run: `pnpm --dir web vitest run src/features/data-packages-index`
Expected: FAIL on the missing modules.

- [ ] **Step 3: Implement.**
  - `types.ts` re-exports the generated schema types:

    ```ts
    import type { components } from '../../api/schema'
    export type DataPackagesOverview = components['schemas']['DataPackagesOverview']
    export type OverviewPackage = components['schemas']['OverviewPackage']
    export type OverviewDomain = components['schemas']['OverviewDomain']
    export type OverviewShare = components['schemas']['OverviewShare']
    ```

    Check the generated file's path against C's `features/package-detail/types.ts` import.
  - `api.ts` mirrors C's `features/package-detail/api.ts`, with one `get()` on `/api/admin/data-packages/overview`.
  - `columns.tsx` builds the cells from the legacy markup above. It owns `shareReadout`, `PACKAGE_FACETS`, `DOMAIN_FACETS`, `matchesPackage` and `matchesDomain`. They sit together because the facets read the same per-row facts as the cells. Name the tier helper `tierSet(shares)`:

    ```ts
    const TIER: Record<OverviewShare['requirement'], string> = { required: 'Automatic', available: 'Optional' }
    export const tierSet = (shares: OverviewShare[]) => [...new Set(shares.map((s) => TIER[s.requirement]))].sort()
    ```

  - Drop `facets.ts` from the file list if `columns.tsx` holds the facets. It exists only if the file passes about 250 lines.

- [ ] **Step 4: Run the test and confirm it passes**

Run: `pnpm --dir web vitest run src/features/data-packages-index`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add web/src/features/data-packages-index
git commit -m "Add data-packages index columns, facets and API client"
```

### Task 8: The route

**Files:**
- Create: `web/src/routes/admin/data-packages/index.tsx`
- Test: `web/src/routes/admin/data-packages/index.test.tsx`
- Modify: `web/spa-routes.json` (add the entry with `"spa": false`)

**Interfaces:**
- Consumes: `IndexPage`, `IndexSection`, `Note` (from C) and `FacetSelection` from `../../../patterns`, plus Task 7's exports.

- [ ] **Step 1: Write the failing test.** Mount the route with a mocked `api` that returns one package, one domain and two unpackaged tables. Copy the render harness from C's `routes/admin/data-packages/$package_id.test.tsx`. Assert:
  - the page title;
  - the notice `2 tables in no package`, using the template's exact sentence from `grep -n "apg-strip--warn" -A6 app/web/templates/admin_data_packages.html`, with its link `Assign these tables →` to `/admin/tables?unpackaged=1`;
  - both section headings, `Data Packages` and `Memory Domains`;
  - the head actions `Suggest packages by bucket` and `+ New package`;
  - the head readouts `1 package` and `1 domain` in `.apg-sechead__count`, asserted apart from the toolbar's `.fbar__count` (both read `1 package` at rest, so a text match alone cannot tell them apart); with zero packages the head still reads `0 packages`, as the template's `{{ package_cards|length }} package{{ '' if … == 1 else 's' }}`;
  - both search boxes by label, `Search data packages` and the domain one from the template;
  - the counts `1 package` and `1 domain`;
  - with an overview of zero packages, the h3 `No Data Packages yet` and `Create the first one`, and no package search box;
  - typing `zzz` into `Search data packages` keeps the packages header row, renders no body row, and shows `No packages match these filters.` in a `div.adp-noresults` that follows the `table.adp-table`;
  - the packages table carries `data-table adp-table data-table--pinned-actions` and a five-`col` colgroup, and each section is `section.index-section.adp-section`.

- [ ] **Step 2: Run the test and confirm it fails.** Run `pnpm --dir web vitest run src/routes/admin/data-packages/index.test.tsx`. It fails with no route.

- [ ] **Step 3: Implement**

```tsx
// web/src/routes/admin/data-packages/index.tsx
import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { IndexPage, IndexSection, Note, type FacetSelection } from '../../../patterns'
import { overviewApi } from '../../../features/data-packages-index/api'
import {
  DOMAIN_COLUMNS,
  DOMAIN_FACETS,
  matchesDomain,
  matchesPackage,
  PACKAGE_ACTIONS_COLUMN,
  PACKAGE_COLUMNS,
  PACKAGE_FACETS,
  packageRowActions,
} from '../../../features/data-packages-index/columns'

export const Route = createFileRoute('/admin/data-packages/')({ component: DataPackagesIndexRoute })

/** The section head's readout, `apg-sechead__count`: "{n} package(s)", as the
    template pluralises it. Unlike the toolbar count it ignores filters. */
function headCount(n: number, noun: string): string {
  return `${n} ${noun}${n === 1 ? '' : 's'}`
}

function DataPackagesIndexRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => overviewApi(api), [api])
  const q = useQuery({ queryKey: ['data-packages-overview'], queryFn: () => client.get() })
  const [pkgTerm, setPkgTerm] = useState('')
  const [pkgSel, setPkgSel] = useState<FacetSelection>({})
  const [domTerm, setDomTerm] = useState('')
  const [domSel, setDomSel] = useState<FacetSelection>({})

  const pick = <K extends 'packages' | 'domains'>(k: K) => ({
    data: q.data?.[k],
    isPending: q.isPending,
    isError: q.isError,
    error: q.error,
  })
  const unpackaged = q.data?.unpackaged_tables ?? []

  return (
    <IndexPage
      header={{ title: 'Data Packages & Memory Domains' /* copy hero title + subtitle from the template */ }}
      notice={
        unpackaged.length > 0 && (
          <Note tone="warn" action={{ label: 'Assign these tables →', href: '/admin/tables?unpackaged=1', variant: 'primary' }}>
            {/* the template's exact sentence, pluralised as it pluralises */}
            {unpackaged.length} {unpackaged.length === 1 ? 'table' : 'tables'} in no package — …
          </Note>
        )
      }
      sections={
        <>
          <IndexSection
            title="Data Packages"
            meta={headCount(q.data?.packages.length ?? 0, 'package')}
            actions={
              <>
                <a className="btn btn-secondary btn-sm" href="/admin/tables?group_by_bucket=1" title="Create one package per distinct bucket and assign its tables">
                  Suggest packages by bucket
                </a>
                <a className="btn btn-primary btn-sm" href="/admin/data-packages/new?from=admin">
                  + New package
                </a>
              </>
            }
            className="adp-section"
            query={pick('packages')}
            toolbarLabel="Search and filter data packages"
            search={{ label: 'Search data packages', placeholder: 'Search packages…', value: pkgTerm, onChange: setPkgTerm, matches: matchesPackage }}
            facets={{ label: 'Filter data packages', list: PACKAGE_FACETS, selection: pkgSel, onChange: setPkgSel }}
            count={{ noun: 'package' }}
            empty={
              <div className="empty-state">
                <h3>No Data Packages yet</h3>
                {/* the template's paragraph + "Create the first one" link, verbatim */}
              </div>
            }
            nothingFound={<div className="adp-noresults">No packages match these filters.</div>}
            body={{
              columns: PACKAGE_COLUMNS,
              rowKey: (r) => r.id,
              rowActions: packageRowActions,
              pinnedActions: true,
              tableExtraClassName: 'adp-table',
              actionsColumn: PACKAGE_ACTIONS_COLUMN,
              messages: { loading: 'Loading data packages…', empty: '' },
            }}
          />
          <IndexSection
            title="Memory Domains"
            meta={headCount(q.data?.domains.length ?? 0, 'domain')}
            className="adp-section"
            query={pick('domains')}
            toolbarLabel="Search and filter memory domains"
            search={{ label: 'Search memory domains', placeholder: 'Search domains…', value: domTerm, onChange: setDomTerm, matches: matchesDomain }}
            facets={{ label: 'Filter memory domains', list: DOMAIN_FACETS, selection: domSel, onChange: setDomSel }}
            count={{ noun: 'domain' }}
            empty={
              <div className="empty-state">
                <h3>No Memory Domains yet</h3>
                <p>
                  Create one from <a href="/admin/corporate-memory">/admin/corporate-memory</a>.
                </p>
              </div>
            }
            nothingFound={<div className="adp-noresults">No memory domains match these filters.</div>}
            body={{
              columns: DOMAIN_COLUMNS,
              rowKey: (r) => r.id,
              tableExtraClassName: 'adp-table',
              messages: { loading: 'Loading memory domains…', empty: '' },
            }}
          />
        </>
      }
    />
  )
}
```

The three inline comments mark text to copy verbatim from the template before the test passes: the hero title and subtitle, the strip sentence and the packages empty-state paragraph. Every string in the test comes from the template, and the structure gate in Task 9 fails on any drift. The head readout (`meta`) is the unfiltered total, `admin_data_packages.html` lines 299 and 490; it renders while loading as `0 packages`, as the head renders before the list. The tab strip comes from PR 1b: add `"section_tabs": true` to the `/admin/data-packages` entry in `web/spa-routes.json`, and pass `tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/data-packages')} />}` to `IndexPage`, with `bootstrap` from `Route.useRouteContext()`. Check in the template whether `+ New package` sits in the tab strip or in the section head, and put it where the template has it.

Add the `web/spa-routes.json` entry:

```json
{
  "path": "/admin/data-packages",
  "spa": false,
  "title": "Data Packages & Memory Domains",
  "chrome": "admin",
  "admin": true,
  "stylesheets": ["css/filter_toolbar.css", "css/catalog_card.css", "css/admin_data_packages.css"]
}
```

Keep the title identical to the Jinja page's `<title>`. The stylesheets are the template's own `<link>`s in the same order: `filter_toolbar.css` and `catalog_card.css` (lines 52–53), then the sheet Task 6 extracts. Check with `grep -n 'rel="stylesheet"' app/web/templates/admin_data_packages.html` before committing. Then run `python3 scripts/list_web_routes.py` to confirm there is no drift.

- [ ] **Step 4: Run the route test and `pnpm --dir web check`, and confirm they pass.** Initial JS stays under 150 KB gzip, and the page chunk shows as its own lazy file in the build output.

- [ ] **Step 5: Commit**

```bash
git add web/src/routes/admin/data-packages/index.tsx web/src/routes/admin/data-packages/index.test.tsx web/spa-routes.json web/src/routeTree.gen.ts
git commit -m "Add React route for /admin/data-packages (not yet flipped)"
```

### Task 9: Flip, gates and scorecard

PR 1b must be on `main` before this task. The structure gate compares everything under `.admin-main`, so it fails on the three missing `.admin-tabs` links when the strip is absent, which is what it should do.

**Files:**
- Modify: `web/spa-routes.json`: `"spa": true`
- Modify: `tests/test_web_admin_data_packages*.py`, `tests/test_api_data_packages_overview.py::test_page_and_api_agree`: the HTML assertions move to `/_legacy/admin/data-packages`
- Modify: `web/gates/pages.json`, `web/gates/a11y-allowlist.json` if a re-record is needed
- Modify: `docs/frontend-spa.md`, the "Pilot scorecard"
- Create: `web/gates/data-packages-filters.spec.ts`
- Create: `changelog.d/spa-admin-data-packages-index.md`

- [ ] **Step 1: Flip** the entry to `"spa": true`. Re-point every Jinja HTML assertion to `/_legacy/admin/data-packages`. Find them with `grep -rln '"/admin/data-packages"' tests/`, and note that `/admin/data-packages/new` and `/{id}` stay as they are. Run `.venv/bin/pytest tests/test_spa_role_parity.py tests/test_spa_shell.py tests/test_web_admin_data_packages*.py -q`.
  Expected: PASS. Five roles get identical status codes and redirects on both twins, and the literal sibling `/admin/data-packages/new` still resolves to Jinja.
- [ ] **Step 2: Gates, both with data and empty.** Run `AGNES_GATES_PORT=8103 web/gates/serve.sh start && AGNES_GATES_BASE_URL=http://127.0.0.1:8103 pnpm --dir web gates`. The instance setup seeds one shared package, so the structure gate compares the filled page. Then compare the empty state once by hand: on a fresh `DATA_DIR` with no packages, open `/admin/data-packages` and `/_legacy/admin/data-packages` and compare the visible text.
  Expected: structure PASS, a11y no worse than legacy, and pixel advisory only.
- [ ] **Step 3: Gate the filtered states.** The structure gate sees only the resting page, with the menu closed and nothing applied. A filtered or nothing-found state that drifts from legacy would pass it. Add a Playwright spec that drives both twins through the same steps and compares what they show:

```ts
// web/gates/data-packages-filters.spec.ts
import { expect, test, type Page } from '@playwright/test'
import { loadManifest } from './lib/manifest'
import { gotoSettled, installClock, runSeed } from './lib/render'

const manifest = loadManifest()
const PATH = '/admin/data-packages'
const entry = manifest.pages.find((p) => p.path === PATH)!

interface Seen {
  count: string
  badge: string
  chip: string
  noResults: string
  headerCells: number
  /** `data-single-cat` of the open menu, '' when the menu is closed or full. */
  single: string
  /** Categories visible in the open menu; 0 when it is closed. */
  cats: number
}

// Everything is scoped to the first section: the packages list.
async function walk(page: Page, path: string): Promise<Seen[]> {
  await gotoSettled(page, path, entry)
  const pkg = page.locator('.adp-section').first()
  const seen: Seen[] = []
  const read = async () =>
    seen.push({
      count: (await pkg.locator('.fbar__count').textContent())?.trim() ?? '',
      badge: (await pkg.locator('.fbar-filter__n').isVisible())
        ? ((await pkg.locator('.fbar-filter__n').textContent())?.trim() ?? '')
        : '',
      chip: (await pkg.locator('.fbar-chip').count())
        ? ((await pkg.locator('.fbar-chip__edit').first().getAttribute('aria-label')) ?? '')
        : '',
      noResults: (await pkg.locator('.adp-noresults').isVisible())
        ? ((await pkg.locator('.adp-noresults').textContent())?.trim() ?? '')
        : '',
      headerCells: await pkg.locator('thead th').count(),
      single: (await pkg.locator('.fbar-menu').isVisible())
        ? ((await pkg.locator('.fbar-menu').getAttribute('data-single-cat')) ?? '')
        : '',
      cats: (await pkg.locator('.fbar-menu').isVisible())
        ? await pkg.locator('.fbar-cat:visible').count()
        : 0,
    })

  await pkg.getByRole('button', { name: /^Filter/ }).click()
  await pkg.getByRole('button', { name: /^Sharing/ }).click()
  await page.getByRole('checkbox', { name: 'Shared', exact: true }).check()
  await pkg.getByRole('button', { name: 'Done' }).click()
  await read() // filtered: badge 1, one chip, "V of N packages"

  await pkg.locator('.fbar-chip__edit').first().click()
  await read() // chip edit: single-category menu, only Sharing visible
  await page.keyboard.press('Escape')

  await pkg.getByRole('button', { name: 'Clear Sharing filter' }).click()
  await read() // cleared: no badge, no chip, menu closed

  await pkg.getByRole('searchbox', { name: 'Search data packages' }).fill('zzz')
  await read() // nothing found: header kept, .adp-noresults shown
  return seen
}

test('/admin/data-packages filters behave as /_legacy/admin/data-packages', async ({ page }) => {
  await installClock(page, entry, manifest)
  const path = await runSeed(page, entry, manifest)
  const react = await walk(page, path)
  const legacy = await walk(page, `/_legacy${path}`)
  expect(react).toEqual(legacy)
  expect(react[0].badge).toBe('1')
  expect(react[0].chip).toBe('Edit filter — Sharing: Shared')
  expect(react[1].single).toBe('shared')
  expect(react[1].cats).toBe(1)
  expect(react[3].noResults).toBe('No packages match these filters.')
  expect(react[3].headerCells).toBeGreaterThan(0)
})
```

The seed shares one package, so `Shared` is always offered. Run `AGNES_GATES_BASE_URL=http://127.0.0.1:8102 pnpm --dir web exec playwright test data-packages-filters`. Expected: PASS. If a legacy locator differs from the one above (the legacy search box, for example, may not have the searchbox role), fix the locator so it finds the element on both twins. Never special-case one twin.

- [ ] **Step 4: Scorecard row.** Add a row under "Pilot scorecard" in `docs/frontend-spa.md` for `/admin/data-packages`, using the columns the existing rows use. Also record the numbers the earlier row left out, from `created_at` to `mergedAt`:
  - wall-clock from the first commit to merge;
  - the number of Devin review rounds and threads;
  - the number of `main` merges or conflicts.
- [ ] **Step 5: Changelog fragment**

```markdown
<!-- changelog.d/spa-admin-data-packages-index.md -->
### Changed

- `/admin/data-packages` now renders in the React frontend. It shows the same two lists, filters and warnings as before. The previous page stays reachable at `/_legacy/admin/data-packages`. The inventory it shows is also available as `GET /api/admin/data-packages/overview`.
```

- [ ] **Step 6: Run the checks and commit.** Run the impacted lane, then the fast lane, then `pnpm --dir web check`. Then:

```bash
git add -A web/spa-routes.json tests docs/frontend-spa.md changelog.d/spa-admin-data-packages-index.md web/gates
git commit -m "Flip /admin/data-packages to React"
```

Open PR 2 as ready.

---

## Self-review

- **Spec coverage.**
  - Index owns a toolbar with search and filters: Tasks 1–3.
  - Tables: `IndexBody`, reused.
  - Row actions: `packageRowActions`.
  - States: `sectionState` plus `empty`.
  - The section tab strip: PR 1b (Task 4b), used in Task 8 and verified by the structure gate in Task 9. The detail page stays tabless, as its template says.
  - Not covered on purpose (YAGNI; this page has none): the view toggle, bulk selection and pagination. The inventory lists them for other Index pages, and each arrives with the first page that needs it, as its own pattern PR.
- **Parity risks** are named where they bite:
  - chip markup (Task 2), section-head markup (Task 3);
  - the copied strings: hero, strip sentence, empty-state paragraph and head count (Task 8);
  - the literal-sibling routing (Task 9);
  - the description fallback, which the Jinja adapters and the API share through `package_description`/`domain_description` (Task 5), so the card text and the search text agree on both twins.
- **Type consistency.**
  - `Facet`, `FacetSelection` and `countText` are defined in Task 1 and used unchanged in Tasks 2, 3 and 8.
  - `IndexSectionProps.facets.list` (Task 3) is what Task 8 passes.
  - The `Overview*` model names match between Task 5 (pydantic) and Task 7 (the generated types); `description` is `str` on both, never nullable.
  - `SectionTab`, `SectionTabs`, `sectionTabsFor` and `IndexPageProps.tabs` are defined in Task 4b and used unchanged in Task 8.
