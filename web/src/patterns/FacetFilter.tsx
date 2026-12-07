import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from 'react'
import { ButtonInline, Checkbox, Label, RadioGroup, SearchInput } from '@keboola/design'
import { ListFilter, Plus } from '@keboola/design/icons'
import { ToolbarButton } from './ToolbarButton'
import { returnFocus, usePointerOpen } from './triggerFocus'
import {
  applyFacets,
  appliedCount,
  chipLabel,
  chipValues,
  facetCounts,
  facetDisplay,
  facetOptions,
  type ExclusiveFacet,
  type ExclusiveFacetOptionTone,
  type Facet,
  type FacetMatch,
  type FacetSelection,
} from './facets'
import { QUICK_FILTER_THRESHOLD, matchesAllTerms } from './quickFilter'
import { StatusMark } from './StatusMark'
import { StateView } from './StateView'
import type { StatusTone } from './statusWords'
import { Segmented } from './Segmented'

const OPTION_TONE: Record<ExclusiveFacetOptionTone, StatusTone> = {
  success: 'ready',
  warn: 'needs-you',
  danger: 'failed',
  muted: 'stopped',
}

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
  loading?: boolean
  onOptionsRetry?: () => void
  trigger?: 'filter' | 'add' | 'icon'
  disabled?: boolean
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
  pop.style.left = '0px'
  pop.style.top = '0px'
  const origin = pop.getBoundingClientRect()
  pop.style.left = `${Math.round(left - origin.left)}px`
  pop.style.top = `${Math.round(top - origin.top)}px`
}

const BOX = '[role=checkbox], [role=radio]'
const POP_FOCUS = `input, ${BOX}`
const CAT_BTN = '.fbar-cat__btn'
const ROW = `${CAT_BTN}, .fbar-cat__toggle [role=checkbox]`

function focusQuietly(el: HTMLElement | null | undefined) {
  if (!el) return
  el.dataset.quiet = ''
  el.focus()
  delete el.dataset.quiet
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

interface CatOptionsProps {
  label: string
  match?: FacetMatch
  onMatchChange?: (match: FacetMatch) => void
  matchLabel?: string
  options: string[]
  picked: readonly string[]
  counts?: Map<string, number>
  single?: boolean
  display?: (value: string) => string
  valueInTitle?: boolean
  onToggle: (value: string) => void
  /** The options changed height; re-place them against the viewport. */
  onFilter: () => void
}

function CatOptions({
  label,
  match,
  onMatchChange,
  matchLabel = 'Match',
  options,
  picked,
  counts,
  single = false,
  display = (v: string) => v,
  valueInTitle = false,
  onToggle,
  onFilter,
}: CatOptionsProps) {
  const [q, setQ] = useState('')
  const arrowFocus = useRef(false)
  const needle = q.trim()
  const searchable = options.length > QUICK_FILTER_THRESHOLD || (valueInTitle && options.length > 1)
  const hit = (v: string) => matchesAllTerms(valueInTitle ? [display(v), v] : display(v), needle)
  const optionText = (v: string) => (
    <span className="fbar-menu__opt-text" title={valueInTitle ? v : undefined}>
      {display(v)}
    </span>
  )
  const shown = options.filter(hit).length
  const optClass = (v: string) =>
    [
      'fbar-menu__opt',
      searchable && !hit(v) ? 'fbar-menu__opt--miss' : '',
      counts && (counts.get(v) ?? 0) === 0 ? 'fbar-menu__opt--empty' : '',
    ]
      .filter(Boolean)
      .join(' ')

  useLayoutEffect(() => {
    onFilter()
  }, [needle, onFilter])

  return (
    <>
      {searchable && (
        <div className="fbar-cat__search">
          <SearchInput
            type="search"
            placeholder="Search…"
            autoComplete="off"
            aria-label={`Search ${label} options`}
            value={q}
            disableDebounce
            onValueChange={setQ}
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
          <Segmented
            type="single"
            size="small"
            aria-label={`${label}: match any or all`}
            value={match ?? 'any'}
            onValueChange={(next) => {
              if (next === 'any' || next === 'all') onMatchChange(next)
            }}
          >
            <Segmented.Item value="any">Any</Segmented.Item>
            <Segmented.Item value="all">All</Segmented.Item>
          </Segmented>
        </div>
      )}
      {onMatchChange && match === 'all' && picked.length > 0 && (
        <p className="fbar-cat__match-hint">
          Only values found together with the ticked ones. Choose Any to see all.
        </p>
      )}
      {single ? (
        <RadioGroup
          orientation="vertical"
          className="fbar-menu__radios"
          aria-label={label}
          value={picked[0] ?? ''}
          onValueChange={onToggle}
        >
          {options.map((v) => (
            <RadioGroup.Item
              className={optClass(v)}
              key={v}
              value={v}
              aria-description={valueInTitle ? v : undefined}
              onFocus={() => {
                arrowFocus.current = true
                queueMicrotask(() => {
                  arrowFocus.current = false
                })
              }}
              onClick={(e) => {
                if (e.currentTarget.dataset.quiet !== undefined) e.preventDefault()
                else if (!arrowFocus.current && picked.includes(v)) onToggle(v)
              }}
            >
              {optionText(v)}
              {counts && <span className="fbar-menu__opt-n">{counts.get(v) ?? 0}</span>}
            </RadioGroup.Item>
          ))}
        </RadioGroup>
      ) : (
        options.map((v) => (
          <Label className={optClass(v)} key={v}>
            <Checkbox
              checked={picked.includes(v)}
              onCheckedChange={() => onToggle(v)}
              aria-description={valueInTitle ? v : undefined}
            />
            {optionText(v)}
            {counts && <span className="fbar-menu__opt-n">{counts.get(v) ?? 0}</span>}
          </Label>
        ))
      )}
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
  loading = false,
  onOptionsRetry,
  trigger = 'filter',
  disabled = false,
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
  const pointer = usePointerOpen()
  const popEl = useRef<HTMLDivElement>(null)
  const n = appliedCount(selection)
  const optionsFailed = onOptionsRetry !== undefined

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
  }, [open, openCat, place, selection, loading, optionsFailed])

  // A chip edit lands on the category's search field, else its first option,
  // as `openCategory` does.
  useEffect(() => {
    if (!open || !single) return
    const scope = popEl.current ?? menuEl.current?.querySelector('.fbar-cat.is-single')
    focusQuietly(scope?.querySelector<HTMLElement>(POP_FOCUS))
  }, [open, single, openCat])

  useEffect(() => {
    if (!focusPop.current) return
    focusPop.current = false
    focusQuietly(popEl.current?.querySelector<HTMLElement>(POP_FOCUS))
  }, [openCat])

  const onMenuKey = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (event.defaultPrevented) return
    const menuNode = menuEl.current
    const target = event.target as HTMLElement
    if (!menuNode) return
    const cats = Array.from(menuNode.querySelectorAll<HTMLButtonElement>(ROW)).filter(
      (el) => !single || el.closest('.fbar-cat')?.classList.contains('is-single'),
    )
    const catIndex = cats.indexOf(target as HTMLButtonElement)
    const inPop = popEl.current?.contains(target) ?? false
    const move = event.key === 'ArrowDown' ? 1 : event.key === 'ArrowUp' ? -1 : 0
    if (catIndex >= 0) {
      if (move !== 0) {
        event.preventDefault()
        cats[(catIndex + move + cats.length) % cats.length]?.focus()
      } else if (event.key === 'ArrowRight' && target.matches(CAT_BTN)) {
        event.preventDefault()
        const key = target.closest<HTMLElement>('.fbar-cat')?.dataset.cat
        if (!key) return
        if (openCat === key) focusQuietly(popEl.current?.querySelector<HTMLElement>(POP_FOCUS))
        else {
          focusPop.current = true
          setOpenCat(key)
        }
      }
      return
    }
    if (!inPop || !popEl.current) return
    const isBox = target.matches(BOX)
    const boxes = Array.from(
      popEl.current.querySelectorAll<HTMLElement>(
        `.fbar-menu__opt:not(.fbar-menu__opt--miss) :is(${BOX})`,
      ),
    )
    if (!isBox) {
      if (event.key === 'ArrowDown' && boxes[0]) {
        event.preventDefault()
        focusQuietly(boxes[0])
      }
      return
    }
    if (event.key === 'ArrowLeft') {
      event.preventDefault()
      const catButton = popEl.current.parentElement?.querySelector<HTMLButtonElement>(CAT_BTN)
      setOpenCat(null)
      catButton?.focus()
    } else if (move !== 0) {
      event.preventDefault()
      const i = boxes.indexOf(target)
      focusQuietly(boxes[(i + move + boxes.length) % boxes.length])
    }
  }

  useEffect(() => {
    if (!open) openedByHover.current = false
    const active = document.activeElement
    if (open && !single && !menuEl.current?.contains(active))
      menuEl.current?.querySelector<HTMLButtonElement>(ROW)?.focus()
    if (!open && wasOpen.current && (active === document.body || active === null))
      returnFocus(button.current, pointer.openedByPointer())
    wasOpen.current = open
  }, [open, single, pointer])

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
        <ToolbarButton
          ref={button}
          iconOnly={n > 0}
          icon={<Plus aria-hidden size={16} />}
          aria-haspopup="true"
          aria-expanded={open}
          aria-label={n > 0 ? 'Add filter' : undefined}
          title={n > 0 ? 'Add filter' : undefined}
          active={n > 0}
          onClick={toggleMenu}
          {...pointer.triggerProps}
        >
          {n > 0 ? null : 'Add filter'}
        </ToolbarButton>
      ) : trigger === 'icon' ? (
        <ToolbarButton
          ref={button}
          iconOnly
          icon={<ListFilter aria-hidden size={16} />}
          aria-haspopup="true"
          aria-expanded={open}
          aria-label={n > 0 ? `Filter, ${n} applied` : 'Filter'}
          title="Filter"
          active={n > 0}
          disabled={disabled}
          onClick={toggleMenu}
          {...pointer.triggerProps}
        />
      ) : (
        <ToolbarButton
          ref={button}
          icon={<ListFilter aria-hidden size={16} />}
          aria-haspopup="true"
          aria-expanded={open}
          aria-label={n > 0 ? `Filter, ${n} applied` : undefined}
          active={n > 0}
          count={n}
          disabled={disabled}
          onClick={toggleMenu}
          {...pointer.triggerProps}
        >
          Filter
        </ToolbarButton>
      )}
      {open && (
        <div
          className={
            single ? 'fbar-menu fbar-menu--cats fbar-menu--single' : 'fbar-menu fbar-menu--cats'
          }
          data-single-cat={single ? (openCat ?? undefined) : undefined}
          role="menu"
          aria-label={label}
          aria-busy={loading || undefined}
          ref={menuEl}
          onKeyDown={onMenuKey}
        >
          {loading ? (
            <StateView state="loading" message="Loading filter options…" />
          ) : optionsFailed ? (
            <StateView
              state="failed"
              message="Filter options couldn’t be loaded."
              action={<ButtonInline onClick={onOptionsRetry}>Try again</ButtonInline>}
            />
          ) : null}
          {facets.map((f) => {
            const picked = selection[f.key] ?? []
            const optionCounts = f.counts
              ? new Map(Object.entries(f.counts))
              : counts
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
            if (f.toggle) {
              const on = picked.length > 0
              const value = options[0]!
              return (
                <ToggleRow
                  key={f.key}
                  facet={f}
                  alone={single && catOpen}
                  checked={on}
                  count={optionCounts ? (optionCounts.get(value) ?? 0) : undefined}
                  onCheckedChange={() =>
                    onChange(on ? without(selection, f.key) : { ...selection, [f.key]: [value] })
                  }
                />
              )
            }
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
                <ButtonInline
                  variant="custom"
                  color="custom"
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
                </ButtonInline>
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
                      display={facetDisplay(f, options)}
                      valueInTitle={f.valueInTitle}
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
            <ButtonInline variant="custom" color="custom" onClick={() => onChange({})}>
              Clear
            </ButtonInline>
            <ButtonInline variant="custom" color="custom" onClick={() => setOpen(false)}>
              Done
            </ButtonInline>
          </div>
        </div>
      )}
    </div>
  )
}

function ToggleRow({
  facet: { key, label, description },
  alone,
  checked,
  count,
  onCheckedChange,
}: {
  facet: Pick<Facet<unknown>, 'key' | 'label' | 'description'>
  alone: boolean
  checked: boolean
  count?: number
  onCheckedChange: () => void
}) {
  const id = useId()
  return (
    <Label
      className={alone ? 'fbar-cat fbar-cat__toggle is-single' : 'fbar-cat fbar-cat__toggle'}
      data-cat={key}
    >
      <span className="fbar-cat__box">
        <Checkbox
          checked={checked}
          aria-labelledby={`${id}-label`}
          aria-describedby={description ? `${id}-description` : undefined}
          onCheckedChange={onCheckedChange}
          onKeyDown={(event) => {
            if (event.key !== 'Enter') return
            event.preventDefault()
            if (!event.repeat) onCheckedChange()
          }}
        />
      </span>
      <span className="fbar-cat__text">
        <span className="fbar-cat__label" id={`${id}-label`}>
          {label}
        </span>
        {description && (
          <span className="fbar-cat__description" id={`${id}-description`}>
            {description}
          </span>
        )}
      </span>
      {count !== undefined && (
        <span className="fbar-cat__end">
          <span className="fbar-menu__opt-n">{count}</span>
        </span>
      )}
    </Label>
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
        const picked = selection[f.key] ?? []
        const vals = picked.map(
          facetDisplay(f, [...(f.options ?? []), ...Object.keys(f.counts ?? {}), ...picked]),
        )
        const label = chipLabel(f, vals.length)
        const full = f.toggle ? label : `${label}: ${vals.join(', ')}`
        return (
          <span className="fbar-chip" data-chip={f.key} key={f.key}>
            <ButtonInline
              variant="custom"
              color="custom"
              className="fbar-chip__edit"
              title={f.valueInTitle ? `${full} (${picked.join(', ')})` : full}
              aria-label={`Edit filter — ${full}`}
              onClick={() => onEdit?.(f.key)}
            >
              <span className="fbar-chip__label">{f.toggle ? label : `${label}:`}</span>
              {f.toggle ? null : <span className="fbar-chip__vals">{chipValues(vals)}</span>}
            </ButtonInline>
            <ButtonInline
              variant="custom"
              color="custom"
              className="fbar-chip__x"
              aria-label={`Clear ${f.label} filter`}
              onClick={() => onChange(without(selection, f.key))}
            >
              ×
            </ButtonInline>
          </span>
        )
      })}
      {clearAll && (
        <ButtonInline
          variant="custom"
          color="custom"
          className="fbar-chips__clear"
          onClick={() => onChange({})}
        >
          Clear all
        </ButtonInline>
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
      <Segmented
        type="single"
        className={
          compact ? 'fbar-exclusive-cards fbar-exclusive-cards--compact' : 'fbar-exclusive-cards'
        }
        aria-label={facet.label}
        value={current === undefined ? undefined : toItem(current)}
        onValueChange={handleValueChange}
      >
        {facet.options.map((o, i) => (
          <Segmented.Item
            key={o.value}
            value={String(i)}
            className="fbar-exclusive-cards__opt"
            aria-controls={controls}
            disabled={o.disabled}
          >
            <span className="fbar-exclusive-cards__text">
              <span className="fbar-exclusive-cards__head">
                {o.tone && <StatusMark tone={OPTION_TONE[o.tone]} bare />}
                <span className="fbar-exclusive-cards__value">{o.count}</span>
              </span>{' '}
              <span className="fbar-exclusive-cards__label">{o.label}</span>
            </span>
          </Segmented.Item>
        ))}
      </Segmented>
    )
  }

  return (
    <Segmented
      type="single"
      size="small"
      className="fbar-exclusive"
      aria-label={facet.label}
      value={current === undefined ? undefined : toItem(current)}
      onValueChange={handleValueChange}
    >
      {facet.options.map((o, i) => (
        <Segmented.Item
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
        </Segmented.Item>
      ))}
    </Segmented>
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
    <ButtonInline
      variant="custom"
      color="custom"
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
    </ButtonInline>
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
          <ButtonInline
            key={t.value}
            variant="custom"
            color="custom"
            ref={(el) => {
              refs.current[i] = el
            }}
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
          </ButtonInline>
        )
      })}
    </div>
  )
}
