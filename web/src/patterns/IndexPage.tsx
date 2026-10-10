import { Button, SearchInput, ToggleGroup } from '@keboola/design'
import { LayoutGrid, Menu } from '@keboola/design/icons'
import { useState, type ReactNode } from 'react'
import { applyFacets, appliedCount, countText } from './facets'
import { FacetChipRow, FacetMenuControl, type ListFacets } from './facetBar'
import { useFacetMenu } from './FacetFilter'
import { IndexBody, type IndexBodyProps, type IndexView } from './IndexBody'
import { usePaneHost } from './PaneHost'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import type { ViewState } from './StateView'
import { useNarrow } from './useNarrow'

export interface QueryLike<T> {
  data?: T
  isPending: boolean
  isError: boolean
  error?: unknown
}

export interface IndexSearch<T> {
  label: string
  placeholder?: string
  value: string
  onChange: (v: string) => void
  matches: (row: T, term: string) => boolean
}

export type PrimaryAction = { label: string } & ({ onClick: () => void } | { href: string })

interface IndexPageBase {
  header: PageHeaderProps
  /** The section's tab strip (`SectionTabs`), fed by `sectionTabsFor(bootstrap,
      path)` — rendered directly after the header, exactly as `_admin_tabs.html`
      sits under the Jinja twin's hero. Omitted (not merely empty) on a page
      below its section's lenses, e.g. a detail page. */
  tabs?: ReactNode
  /** The view tab row (`ViewTabs`), between the section tabs and the toolbar. */
  views?: ReactNode
  /** The page's one primary action; rendered in the page header, never the toolbar. */
  primaryAction?: PrimaryAction
  intro?: ReactNode
  /** A page-level strip above the list(s) — e.g. a `Note` warning. */
  notice?: ReactNode
  children?: ReactNode // dialogs (ConfirmAction, the page's edit dialog) and toasts
}

/** Offers a Table / Cards switch in the toolbar. `card` renders one record's
    content; the row actions render in the card's footer, so a page supplies
    one `rowActions` for both views. */
export interface IndexCards<T> {
  card: (row: T) => ReactNode
  /** Remembers the viewer's choice in this browser (per page); a missing or
      blocked `localStorage` just falls back to `defaultView`. */
  storageKey?: string
  /** The view shown until the viewer picks one — `'cards'` for a page whose
      legacy twin was a card grid. Defaults to `'table'`. */
  defaultView?: IndexView
  switchable?: boolean
}

export interface IndexPageSingle<T> {
  query: QueryLike<T[]>
  search?: IndexSearch<T>
  /** A control on the toolbar's leading side, after the search — e.g. an
      `ExclusiveFacetFilter` that picks which rows the query loads. */
  filter?: ReactNode
  /** The Filter menu (multi-select categories) in the toolbar, with the applied
      chips and an "N of M" count under it. Same shape as `IndexSection`'s. */
  facets?: ListFacets<T> & { noun?: string }
  /** The Display menu (`DisplayMenu`) at the toolbar's right. Owns layout, so
      the cards toggle does not render beside it. */
  display?: ReactNode
  cards?: IndexCards<T>
  body: Omit<IndexBodyProps<T>, 'rows' | 'state' | 'view' | 'card'>
  sections?: never
}

export interface IndexPageSections {
  /** One or more `<IndexSection>`s — elements, not an array of props, so each
      section keeps its own row type. */
  sections: ReactNode
  query?: never
  search?: never
  filter?: never
  facets?: never
  display?: never
  cards?: never
  body?: never
}

export type IndexPageProps<T> = IndexPageBase & (IndexPageSingle<T> | IndexPageSections)

function deriveState<T>(query: QueryLike<T[]>, rows: T[], narrowed: boolean): ViewState | 'ready' {
  if (query.isPending) return 'loading'
  if (query.isError) return 'failed'
  if ((query.data ?? []).length === 0) return 'empty'
  if (narrowed && rows.length === 0) return 'nothing_found'
  return 'ready'
}

function PrimaryActionButton({ action }: { action: PrimaryAction }) {
  if ('href' in action) {
    return (
      <Button asChild variant="primary">
        <a href={action.href}>{action.label}</a>
      </Button>
    )
  }
  return (
    <Button type="button" variant="primary" onClick={action.onClick}>
      {action.label}
    </Button>
  )
}

/** The index/list archetype. Single-list mode (the pilot,
    `/admin/knowledge-digests`) is a header, an optional search-plus-primary-
    action toolbar and one table body that renders one of the six view states
    or the ready rows. Sections mode stacks titled `IndexSection`s under one
    header, for pages that inventory more than one kind of thing. */
export function IndexPage<T>(props: IndexPageProps<T>) {
  const { header, tabs, views, primaryAction, intro, notice, children } = props
  const host = usePaneHost()
  return (
    <>
      <div className="index-page" data-in-pane={host ? '' : undefined}>
        <PageHeader
          {...header}
          primaryAction={
            header.primaryAction ??
            (primaryAction ? <PrimaryActionButton action={primaryAction} /> : undefined)
          }
        />
        {tabs}
        {views}
        {host ? null : intro}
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

const VIEW_KEY_PREFIX = 'agnes.indexView:'

function readView(storageKey: string | undefined, fallback: IndexView): IndexView {
  if (!storageKey) return fallback
  try {
    const stored = window.localStorage.getItem(VIEW_KEY_PREFIX + storageKey)
    return stored !== null && isView(stored) ? stored : fallback
  } catch {
    return fallback
  }
}

function writeView(storageKey: string | undefined, view: IndexView) {
  if (!storageKey) return
  try {
    window.localStorage.setItem(VIEW_KEY_PREFIX + storageKey, view)
  } catch {
    // A private window or blocked site data: the choice lasts this visit only.
  }
}

// Icon-only, like the Library page's table/grid toggle (the same two glyphs):
// the accessible name lives on each item, the title gives sighted users the
// same words on hover.
const VIEWS: { value: IndexView; label: string; icon: ReactNode }[] = [
  { value: 'table', label: 'Table view', icon: <Menu aria-hidden size={16} /> },
  { value: 'cards', label: 'Cards view', icon: <LayoutGrid aria-hidden size={16} /> },
]

const isView = (v: string): v is IndexView => VIEWS.some((option) => option.value === v)

function ViewSwitch({ view, onChange }: { view: IndexView; onChange: (v: IndexView) => void }) {
  return (
    <ToggleGroup
      type="single"
      size="small"
      className="index-view"
      aria-label="View"
      value={view}
      // A single ToggleGroup reports "" when the active item is clicked again;
      // one view is always shown, so that click keeps the current one.
      onValueChange={(next) => {
        if (isView(next)) onChange(next)
      }}
    >
      {VIEWS.map((v) => (
        <ToggleGroup.Item key={v.value} value={v.value} aria-label={v.label} title={v.label}>
          {v.icon}
        </ToggleGroup.Item>
      ))}
    </ToggleGroup>
  )
}

function SingleList<T>({
  query,
  search,
  filter,
  facets,
  display,
  cards,
  body,
}: IndexPageSingle<T>) {
  const host = usePaneHost()
  const menu = useFacetMenu()
  const narrow = useNarrow()
  const [view, setView] = useState<IndexView>(() =>
    cards
      ? host
        ? 'cards'
        : cards.switchable === false
          ? (cards.defaultView ?? 'table')
          : readView(cards.storageKey, cards.defaultView ?? 'table')
      : 'table',
  )
  const all = query.data ?? []
  const term = search?.value ?? ''
  const searched =
    search && term.trim() !== '' ? all.filter((row) => search.matches(row, term)) : all
  const rows = facets ? applyFacets(searched, facets.list, facets.selection) : searched
  const narrowed = term.trim() !== '' || (facets ? appliedCount(facets.selection) > 0 : false)
  const state = deriveState(query, rows, narrowed)
  const showCards = !display && cards && cards.switchable !== false
  const chooseView = (next: IndexView) => {
    setView(next)
    writeView(cards?.storageKey, next)
  }
  return (
    <>
      {(search || filter || facets || display || showCards) && (
        <div className="index-toolbar">
          {search && (
            <SearchInput
              type="search"
              sizing="medium"
              className="index-toolbar__search"
              placeholder={search.placeholder}
              aria-label={search.label}
              autoComplete="off"
              value={search.value}
              disableDebounce
              allowClear
              onValueChange={search.onChange}
            />
          )}
          {facets && (
            <FacetMenuControl
              facets={facets}
              rows={all}
              menu={menu}
              trigger={narrow ? 'icon' : 'filter'}
            />
          )}
          {filter}
          {(showCards || display) && (
            <div className="index-toolbar__end">
              {showCards && <ViewSwitch view={view} onChange={chooseView} />}
              {display}
            </div>
          )}
        </div>
      )}
      {facets && (narrowed || appliedCount(facets.selection) > 0) && (
        <div className="tw:mb-3 tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-x-4 tw:gap-y-2">
          <FacetChipRow facets={facets} menu={menu} />
          {facets.noun && (
            <span className="fbar__count" role="status" aria-live="polite">
              {countText(rows.length, all.length, facets.noun)}
            </span>
          )}
        </div>
      )}
      <IndexBody
        {...body}
        rows={rows}
        state={state}
        view={cards ? view : 'table'}
        card={cards?.card}
      />
    </>
  )
}
