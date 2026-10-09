import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from 'react'
import { ToggleGroup } from '@keboola/design'
import {
  applyFacets,
  appliedCount,
  chipLabel,
  chipValues,
  facetCounts,
  facetOptions,
  type ExclusiveFacet,
  type Facet,
  type FacetMatch,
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
  counts?: boolean
  trigger?: 'filter' | 'add' | 'icon'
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
  match?: FacetMatch
  onMatchChange?: (match: FacetMatch) => void
  matchLabel?: string
  options: string[]
  picked: readonly string[]
  counts?: Map<string, number>
  single?: boolean
  onToggle: (value: string) => void
  /** The options changed height; re-place them against the viewport. */
  onFilter: () => void
}

/** One category's options — with `setupCatSearch`'s field when there are
    more than ten. The field narrows the OPTIONS, never the rows; a miss is
    `fbar-menu__opt--miss`, as in the legacy script. Escape with a query
    clears it rather than closing the menu. */
function CatOptions({
  label,
  match,
  onMatchChange,
  matchLabel = 'Match',
  options,
  picked,
  counts,
  single = false,
  onToggle,
  onFilter,
}: CatOptionsProps) {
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
      {onMatchChange && (
        <div className="fbar-cat__match">
          <span className="fbar-cat__match-label">{matchLabel}</span>
          <ToggleGroup
            type="single"
            size="small"
            aria-label={`${label}: match any or all`}
            value={match ?? 'any'}
            onValueChange={(next) => {
              if (next === 'any' || next === 'all') onMatchChange(next)
            }}
          >
            <ToggleGroup.Item value="any">Any</ToggleGroup.Item>
            <ToggleGroup.Item value="all">All</ToggleGroup.Item>
          </ToggleGroup>
        </div>
      )}
      {onMatchChange && match === 'all' && picked.length > 0 && (
        <p className="fbar-cat__match-hint">
          Only values found together with the ticked ones. Choose Any to see all.
        </p>
      )}
      {options.map((v) => (
        <label
          className={[
            'fbar-menu__opt',
            searchable && !hit(v) ? 'fbar-menu__opt--miss' : '',
            counts && (counts.get(v) ?? 0) === 0 ? 'fbar-menu__opt--empty' : '',
          ]
            .filter(Boolean)
            .join(' ')}
          key={v}
        >
          {single ? (
            <input
              type="radio"
              name={`fbar-${label}`}
              checked={picked.includes(v)}
              onChange={() => onToggle(v)}
              onClick={() => {
                if (picked.includes(v)) onToggle(v)
              }}
            />
          ) : (
            <input type="checkbox" checked={picked.includes(v)} onChange={() => onToggle(v)} />
          )}
          <span className="fbar-menu__opt-text">{v}</span>
          {counts && <span className="fbar-menu__opt-n">{counts.get(v) ?? 0}</span>}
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
  counts = false,
  trigger = 'filter',
}: FacetFilterProps<T>) {
  const own = useFacetMenu()
  const { open, setOpen, openCat, setOpenCat, single, openAt } = menu ?? own
  const onlyFacet = facets.length === 1 ? facets[0] : undefined
  const toggleMenu = () => {
    if (open || !onlyFacet) setOpen(!open)
    else openAt(onlyFacet.key)
  }
  const root = useRef<HTMLDivElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  const menuEl = useRef<HTMLDivElement>(null)
  const wasOpen = useRef(false)
  const openedByHover = useRef(false)
  const focusPop = useRef(false)
  const popEl = useRef<HTMLDivElement>(null)
  const n = appliedCount(selection)

  const cssMax = useRef<number | null>(null)
  const place = useCallback(() => placeSubmenu(menuEl.current, popEl.current), [])

  // open category's options; again whenever the page scrolls or resizes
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
  }, [open, openCat, place, selection])

  // A chip edit lands on the category's search field, else its first option,
  // as `openCategory` does.
  useEffect(() => {
    if (open && single) popEl.current?.querySelector('input')?.focus()
  }, [open, single, openCat])

  useEffect(() => {
    if (!focusPop.current) return
    focusPop.current = false
    popEl.current?.querySelector<HTMLInputElement>('input')?.focus()
  }, [openCat])

  const onMenuKey = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const menuNode = menuEl.current
    const target = event.target as HTMLElement
    if (!menuNode) return
    const cats = Array.from(menuNode.querySelectorAll<HTMLButtonElement>('.fbar-cat__btn'))
    const catIndex = cats.indexOf(target as HTMLButtonElement)
    const inPop = popEl.current?.contains(target) ?? false
    const move = event.key === 'ArrowDown' ? 1 : event.key === 'ArrowUp' ? -1 : 0
    if (catIndex >= 0) {
      if (move !== 0) {
        event.preventDefault()
        cats[(catIndex + move + cats.length) % cats.length]?.focus()
      } else if (event.key === 'ArrowRight') {
        event.preventDefault()
        const key = target.closest<HTMLElement>('.fbar-cat')?.dataset.cat
        if (!key) return
        if (openCat === key) popEl.current?.querySelector<HTMLInputElement>('input')?.focus()
        else {
          focusPop.current = true
          setOpenCat(key)
        }
      }
      return
    }
    if (!inPop || !popEl.current) return
    const isBox =
      target instanceof HTMLInputElement && (target.type === 'checkbox' || target.type === 'radio')
    const boxes = Array.from(
      popEl.current.querySelectorAll<HTMLInputElement>(
        '.fbar-menu__opt:not(.fbar-menu__opt--miss) input',
      ),
    )
    if (!isBox) {
      if (event.key === 'ArrowDown' && boxes[0]) {
        event.preventDefault()
        boxes[0].focus()
      }
      return
    }
    if (event.key === 'ArrowLeft') {
      event.preventDefault()
      const catButton =
        popEl.current.parentElement?.querySelector<HTMLButtonElement>('.fbar-cat__btn')
      setOpenCat(null)
      catButton?.focus()
    } else if (move !== 0) {
      event.preventDefault()
      const i = boxes.indexOf(target as HTMLInputElement)
      boxes[(i + move + boxes.length) % boxes.length]?.focus()
    }
  }

  useEffect(() => {
    if (!open) openedByHover.current = false
    const active = document.activeElement
    if (open && !single && !menuEl.current?.contains(active))
      menuEl.current?.querySelector<HTMLButtonElement>('.fbar-cat__btn')?.focus()
    if (!open && wasOpen.current && (active === document.body || active === null))
      button.current?.focus()
    wasOpen.current = open
  }, [open, single])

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
      {trigger === 'add' ? (
        <button
          ref={button}
          type="button"
          className={n > 0 ? 'fbar-filter__add fbar-filter__add--icon' : 'fbar-filter__add'}
          aria-haspopup="true"
          aria-expanded={open}
          aria-label={n > 0 ? 'Add filter' : undefined}
          title={n > 0 ? 'Add filter' : undefined}
          onClick={toggleMenu}
        >
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            aria-hidden="true"
          >
            <path d="M12 5v14M5 12h14" />
          </svg>
          {n > 0 ? null : 'Add filter'}
        </button>
      ) : trigger === 'icon' ? (
        <button
          ref={button}
          type="button"
          className={
            n > 0
              ? 'fbar-filter__btn fbar-filter__btn--icon is-active'
              : 'fbar-filter__btn fbar-filter__btn--icon'
          }
          aria-haspopup="true"
          aria-expanded={open}
          aria-label={n > 0 ? `Filter, ${n} applied` : 'Filter'}
          title="Filter"
          onClick={toggleMenu}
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
        </button>
      ) : (
        <button
          ref={button}
          type="button"
          className={n > 0 ? 'fbar-filter__btn is-active' : 'fbar-filter__btn'}
          aria-haspopup="true"
          aria-expanded={open}
          onClick={toggleMenu}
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
      )}
      {open && (
        <div
          className={
            single ? 'fbar-menu fbar-menu--cats fbar-menu--single' : 'fbar-menu fbar-menu--cats'
          }
          data-single-cat={single ? (openCat ?? undefined) : undefined}
          role="menu"
          aria-label={label}
          ref={menuEl}
          onKeyDown={onMenuKey}
        >
          {facets.map((f) => {
            const picked = selection[f.key] ?? []
            const optionCounts = counts
              ? facetCounts(
                  applyFacets(
                    rows,
                    facets.filter((other) => other.key !== f.key || f.match === 'all'),
                    selection,
                  ),
                  f,
                )
              : undefined
            const options = facetOptions(rows, f, picked).filter(
              (v) =>
                !optionCounts ||
                picked.includes(v) ||
                f.options?.includes(v) ||
                (optionCounts.get(v) ?? 0) > 0,
            )
            if (options.length === 0) return null
            const catOpen = openCat === f.key
            return (
              <div
                className={single && catOpen ? 'fbar-cat is-single' : 'fbar-cat'}
                data-cat={f.key}
                key={f.key}
                onPointerEnter={(event) => {
                  if (single || event.pointerType !== 'mouse' || catOpen) return
                  openedByHover.current = true
                  setOpenCat(f.key)
                }}
              >
                <button
                  type="button"
                  className="fbar-cat__btn"
                  aria-haspopup="true"
                  aria-expanded={catOpen}
                  onPointerDown={(event) => {
                    if (event.pointerType !== 'mouse') openedByHover.current = false
                  }}
                  onClick={() => {
                    const keepOpen = catOpen && openedByHover.current
                    openedByHover.current = false
                    if (!keepOpen) setOpenCat(catOpen ? null : f.key)
                  }}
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
                      match={f.match}
                      onMatchChange={f.onMatchChange}
                      matchLabel={f.matchLabel}
                      options={options}
                      picked={picked}
                      counts={optionCounts}
                      single={f.single}
                      onToggle={(v) =>
                        onChange(
                          f.single
                            ? (selection[f.key] ?? []).includes(v)
                              ? without(selection, f.key)
                              : { ...selection, [f.key]: [v] }
                            : toggle(selection, f.key, v),
                        )
                      }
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
  clearAll?: boolean
}

/** One chip per facet with anything applied, then "Clear all". Nothing at
    rest — the legacy row is `hidden` then, so the structure gate sees the same. */
export function FacetChips<T>({
  facets,
  selection,
  onChange,
  onEdit,
  clearAll = true,
}: FacetChipsProps<T>) {
  const applied = facets.filter((f) => (selection[f.key]?.length ?? 0) > 0)
  if (applied.length === 0) return null
  return (
    <div className="fbar-chips">
      {applied.map((f) => {
        const vals = selection[f.key] ?? []
        const label = chipLabel(f, vals.length)
        const full = `${label}: ${vals.join(', ')}`
        return (
          <span className="fbar-chip" data-chip={f.key} key={f.key}>
            <button
              type="button"
              className="fbar-chip__edit"
              title={full}
              aria-label={`Edit filter — ${full}`}
              onClick={() => onEdit?.(f.key)}
            >
              <span className="fbar-chip__label">{label}:</span>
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
      {clearAll && (
        <button type="button" className="fbar-chips__clear" onClick={() => onChange({})}>
          Clear all
        </button>
      )}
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
  variant?: 'segmented' | 'cards'
  compact?: boolean
}

export function ExclusiveFacetFilter({
  facet,
  value,
  onChange,
  controls,
  variant = 'segmented',
  compact = false,
}: ExclusiveFacetFilterProps) {
  const has = (v: string) => facet.options.some((o) => o.value === v)
  const current = has(value)
    ? value
    : has(facet.defaultValue)
      ? facet.defaultValue
      : facet.options[0]?.value
  useEffect(() => {
    if (current !== undefined && current !== value) onChange(current)
  }, [current, value, onChange])

  const toItem = (v: string) => String(facet.options.findIndex((o) => o.value === v))
  const fromItem = (item: string) => facet.options[Number(item)]?.value

  const handleValueChange = (next: string) => {
    const picked = next ? fromItem(next) : undefined
    if (picked !== undefined) onChange(picked)
    else if (variant === 'cards') onChange(facet.defaultValue)
  }

  if (variant === 'cards') {
    return (
      <ToggleGroup
        type="single"
        className={
          compact ? 'fbar-exclusive-cards fbar-exclusive-cards--compact' : 'fbar-exclusive-cards'
        }
        aria-label={facet.label}
        value={current === undefined ? undefined : toItem(current)}
        onValueChange={handleValueChange}
      >
        {facet.options.map((o, i) => (
          <ToggleGroup.Item
            key={o.value}
            value={String(i)}
            className="fbar-exclusive-cards__opt"
            aria-controls={controls}
            disabled={o.disabled}
          >
            <span className="fbar-exclusive-cards__text">
              <span className="fbar-exclusive-cards__head">
                {o.tone && (
                  <span
                    className={`fbar-exclusive-cards__dot fbar-exclusive-cards__dot--${o.tone}`}
                    aria-hidden="true"
                  />
                )}
                <span className="fbar-exclusive-cards__value">{o.count}</span>
              </span>{' '}
              <span className="fbar-exclusive-cards__label">{o.label}</span>
            </span>
          </ToggleGroup.Item>
        ))}
      </ToggleGroup>
    )
  }

  return (
    <ToggleGroup
      type="single"
      size="small"
      className="fbar-exclusive"
      aria-label={facet.label}
      value={current === undefined ? undefined : toItem(current)}
      onValueChange={handleValueChange}
    >
      {facet.options.map((o, i) => (
        <ToggleGroup.Item
          key={o.value}
          value={String(i)}
          className="fbar-exclusive__opt"
          aria-controls={controls}
          disabled={o.disabled}
          onFocus={() => {
            if (o.value !== current) onChange(o.value)
          }}
        >
          {o.label}
          {o.count !== undefined && <span className="fbar-exclusive__count">{o.count}</span>}
        </ToggleGroup.Item>
      ))}
    </ToggleGroup>
  )
}

export interface FacetToggleProps {
  label: string
  pressed: boolean
  onChange: (pressed: boolean) => void
  icon?: ReactNode
  count?: number
}

export function FacetToggle({ label, pressed, onChange, icon, count }: FacetToggleProps) {
  return (
    <button
      type="button"
      className={pressed ? 'fbar-toggle is-active' : 'fbar-toggle'}
      aria-pressed={pressed}
      onClick={() => onChange(!pressed)}
    >
      {icon}
      {label}
      {count !== undefined && (
        <>
          {' '}
          <span className="fbar-toggle__n">{count}</span>
        </>
      )}
    </button>
  )
}

export interface FilterTab {
  value: string
  label: string
  count?: number
}

export interface FilterTabsProps {
  label: string
  tabs: readonly FilterTab[]
  value: string
  onChange: (value: string) => void
}

export function FilterTabs({ label, tabs, value, onChange }: FilterTabsProps) {
  const refs = useRef<(HTMLButtonElement | null)[]>([])
  const current = Math.max(
    0,
    tabs.findIndex((t) => t.value === value),
  )
  const onKey = (e: ReactKeyboardEvent<HTMLButtonElement>, i: number) => {
    const step =
      e.key === 'ArrowRight' || e.key === 'ArrowDown'
        ? 1
        : e.key === 'ArrowLeft' || e.key === 'ArrowUp'
          ? -1
          : 0
    if (step === 0) return
    e.preventDefault()
    const next = (i + step + tabs.length) % tabs.length
    refs.current[next]?.focus()
    const tab = tabs[next]
    if (tab) onChange(tab.value)
  }
  return (
    <div className="tab-strip" role="radiogroup" aria-label={label}>
      {tabs.map((t, i) => {
        const active = i === current
        return (
          <button
            key={t.value}
            ref={(el) => {
              refs.current[i] = el
            }}
            type="button"
            role="radio"
            aria-checked={active}
            tabIndex={active ? 0 : -1}
            className={active ? 'fbar-seg__btn is-active' : 'fbar-seg__btn'}
            onClick={() => onChange(t.value)}
            onKeyDown={(e) => onKey(e, i)}
          >
            <span>{t.label}</span>
            {t.count !== undefined && (
              <>
                {' '}
                <span className="fbar-seg__n">{t.count}</span>
              </>
            )}
          </button>
        )
      })}
    </div>
  )
}
