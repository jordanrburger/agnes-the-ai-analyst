import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import {
  appliedCount,
  chipValues,
  facetOptions,
  type ExclusiveFacet,
  type Facet,
  type FacetSelection,
} from './facets'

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
        Filter{' '}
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

export interface ExclusiveFacetFilterProps {
  facet: ExclusiveFacet
  value: string
  onChange: (next: string) => void
  /** The single element this control's options describe — `aria-controls`
      on every option, as the legacy `.sug-tab` toolbar's `aria-controls`
      names one shared `#sug-list` for all three tabs
      (`admin_studio_suggestions.html`). Omit it for a facet with nothing
      single to point at. */
  controls?: string
}

/**
 * A single-choice facet, exactly one option selected at all times — the
 * "exclusive, default-selected" mode `facets.ts`'s header comment calls
 * out as not yet modelled. Its semantics are derived from the legacy
 * moderation queue's own status toolbar (`app/web/templates/
 * admin_studio_suggestions.html` + `studio_suggestions.js`), which is
 * three `role="tab"` buttons in one `role="tablist"`, `aria-selected`
 * toggled on click, no clear affordance at all (there is no "no status"
 * view) and one default (`pending`) selected on load. That is a valid,
 * if less common, ARIA Tabs shape — several tabs sharing ONE `tabpanel`
 * whose content swaps rather than one tabpanel per tab — so this
 * component keeps the tablist/tab roles and adds what the legacy
 * `<button>`s left to the browser's default tab order: roving
 * `tabIndex` (only the selected option is tabbable) and arrow-key
 * navigation (Left/Up and Right/Down move and select the neighbour,
 * Home/End jump to the first/last option), per the WAI-ARIA APG's
 * automatic-activation Tabs pattern. There is deliberately no menu, no
 * popover and no chip: every option is always visible, so "cannot be
 * cleared to none" holds by construction — there is nothing that removes
 * an option's selected state, only another option's click or keypress
 * that replaces it.
 */
export function ExclusiveFacetFilter({
  facet,
  value,
  onChange,
  controls,
}: ExclusiveFacetFilterProps) {
  const optionRefs = useRef<(HTMLButtonElement | null)[]>([])
  // An unset or stale `value` (a restored choice whose option is gone) still
  // shows one selected, tabbable option: the facet's default, else the first.
  // The fallback is reported back through `onChange`, so a parent that loads
  // rows by `value` loads the option the tab shows, not the stale one.
  const has = (v: string) => facet.options.some((o) => o.value === v)
  const current = has(value)
    ? value
    : has(facet.defaultValue)
      ? facet.defaultValue
      : facet.options[0]?.value
  useEffect(() => {
    if (current !== undefined && current !== value) onChange(current)
  }, [current, value, onChange])

  const selectAt = (index: number) => {
    const n = facet.options.length
    const i = ((index % n) + n) % n
    const option = facet.options[i]
    if (!option) return
    onChange(option.value)
    optionRefs.current[i]?.focus()
  }

  return (
    <div className="fbar-exclusive" role="tablist" aria-label={facet.label}>
      {facet.options.map((o, i) => {
        const selected = o.value === current
        return (
          <button
            key={o.value}
            ref={(el) => {
              optionRefs.current[i] = el
            }}
            type="button"
            role="tab"
            className={selected ? 'fbar-exclusive__opt is-active' : 'fbar-exclusive__opt'}
            aria-selected={selected}
            aria-controls={controls}
            tabIndex={selected ? 0 : -1}
            onClick={() => onChange(o.value)}
            onKeyDown={(e) => {
              switch (e.key) {
                case 'ArrowRight':
                case 'ArrowDown':
                  e.preventDefault()
                  selectAt(i + 1)
                  break
                case 'ArrowLeft':
                case 'ArrowUp':
                  e.preventDefault()
                  selectAt(i - 1)
                  break
                case 'Home':
                  e.preventDefault()
                  selectAt(0)
                  break
                case 'End':
                  e.preventDefault()
                  selectAt(facet.options.length - 1)
                  break
                default:
                  break
              }
            }}
          >
            {o.label}
          </button>
        )
      })}
    </div>
  )
}
