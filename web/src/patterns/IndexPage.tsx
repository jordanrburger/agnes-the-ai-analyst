import { Button, DropdownMenu, SearchInput, ToggleGroup } from '@keboola/design'
import { ChevronDown, LayoutGrid, Menu } from '@keboola/design/icons'
import { useState, type ReactNode } from 'react'
import { applyFacets, appliedCount, countText, type FacetSelection } from './facets'
import {
  mergeFacets,
  SharedToolbarProvider,
  type SharedSection,
  type SharedState,
} from './sharedToolbar'
import { FacetChipRow, FacetMenuControl, type ListFacets } from './facetBar'
import { useFacetMenu } from './FacetFilter'
import {
  IndexBody,
  IndexResults,
  type IndexBodyProps,
  type IndexResultsProps,
  type IndexView,
} from './IndexBody'
import { usePaneHost } from './PaneHost'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import { withSideNav } from './SideNavPage'
import { matchesAllTerms } from './quickFilter'
import type { ViewState } from './StateView'
import { FlatBody, FlatDisplay, isKindGrouping, orderingCompare, type FlatList } from './sharedFlat'
import { useNarrow } from './useNarrow'

export interface QueryLike<T> {
  data?: T
  isPending: boolean
  isError: boolean
  error?: unknown
}

interface IndexSearchBase {
  label: string
  placeholder?: string
  value: string
  onChange: (v: string) => void
}

export interface IndexSearchLocal<T> extends IndexSearchBase {
  searchText: (row: T) => string | string[]
  server?: never
}

export interface IndexSearchServer extends IndexSearchBase {
  server: true
  searchText?: never
}

export type IndexSearch<T> = IndexSearchLocal<T> | IndexSearchServer

export function searchRows<T>(rows: T[], search: IndexSearch<T> | undefined): T[] {
  if (!search || search.server || search.value.trim() === '') return rows
  const { searchText, value } = search
  return rows.filter((row) => matchesAllTerms(searchText(row), value))
}

export type PageAction = { label: string; hint?: string } & (
  { onClick: () => void } | { href: string }
)

export type PrimaryAction = PageAction | { label: string; menu: PageAction[] }

export interface SharedToolbar {
  search?: { label: string; placeholder?: string; value: string; onChange: (v: string) => void }
  facets?: { label: string; selection: FacetSelection; onChange: (s: FacetSelection) => void }
  sections: SharedSection<unknown>[]
  display?: ReactNode
  flat?: FlatList<unknown>
}

interface IndexPageBase {
  header: PageHeaderProps
  /** The section's tab strip (`SectionTabs`), fed by `sectionTabsFor(bootstrap,
      path)` — rendered directly after the header, exactly as `_admin_tabs.html`
      sits under the Jinja twin's hero. Omitted (not merely empty) on a page
      below its section's lenses, e.g. a detail page. */
  tabs?: ReactNode
  views?: ReactNode
  primaryAction?: PrimaryAction
  secondaryAction?: PageAction
  intro?: ReactNode
  /** A page-level strip above the list(s) — e.g. a `Note` warning. */
  notice?: ReactNode
  /** A secondary sidebar of sibling pages (`SideNav`): the page renders
      inside `SideNavPage` beside it. */
  nav?: ReactNode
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
  view?: IndexView
  onViewChange?: (view: IndexView) => void
}

export interface IndexPageSingle<T> {
  query: QueryLike<T[]>
  search?: IndexSearch<T>
  filter?: ReactNode
  facets?: ListFacets<T> & { noun?: string }
  display?: ReactNode
  cards?: IndexCards<T>
  body:
    | Omit<IndexBodyProps<T>, 'rows' | 'state' | 'view' | 'card' | 'onClear'>
    | (Omit<IndexResultsProps<T>, 'onClear'> & { groups?: never })
  sections?: never
  sharedToolbar?: never
}

export interface IndexPageSections {
  /** One or more `<IndexSection>`s — elements, not an array of props, so each
      section keeps its own row type. */
  sections: ReactNode
  sharedToolbar?: SharedToolbar
  query?: never
  search?: never
  filter?: never
  facets?: never
  display?: never
  cards?: never
  body?: never
}

export type IndexPageProps<T> = IndexPageBase & (IndexPageSingle<T> | IndexPageSections)

function deriveState<T>(
  query: QueryLike<T[]>,
  rows: T[],
  narrowed: boolean,
  narrowedOnServer: boolean,
): ViewState | 'ready' {
  if (query.isPending) return 'loading'
  if (query.isError) return 'failed'
  if ((query.data ?? []).length === 0 && !narrowedOnServer) return 'empty'
  if (narrowed && rows.length === 0) return 'nothing_found'
  return 'ready'
}

function ActionButton({
  action,
  variant,
}: {
  action: PageAction
  variant: 'primary' | 'secondary'
}) {
  if ('href' in action) {
    return (
      <Button asChild variant={variant}>
        <a href={action.href} title={action.hint}>
          {action.label}
        </a>
      </Button>
    )
  }
  return (
    <Button type="button" variant={variant} title={action.hint} onClick={action.onClick}>
      {action.label}
    </Button>
  )
}

export function PrimaryActionButton({ action }: { action: PrimaryAction }) {
  if (!('menu' in action)) return <ActionButton action={action} variant="primary" />
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button type="button" variant="primary">
          {action.label}
          <ChevronDown aria-hidden size={16} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end">
        {action.menu.map((item) =>
          'href' in item ? (
            <DropdownMenu.Item key={item.label} asChild>
              <a href={item.href} title={item.hint}>
                {item.label}
              </a>
            </DropdownMenu.Item>
          ) : (
            <DropdownMenu.Item key={item.label} title={item.hint} onSelect={item.onClick}>
              {item.label}
            </DropdownMenu.Item>
          ),
        )}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

function SharedToolbarRow({ toolbar }: { toolbar: SharedToolbar }) {
  const menu = useFacetMenu()
  const narrow = useNarrow()
  const { search, facets, sections, display, flat } = toolbar
  const merged = mergeFacets(sections)
  if (!search && !facets && !display && !flat) return null
  const nothingAtAll = sections.every(
    (s) => !s.isPending && !s.isError && (s.rows?.length ?? 0) === 0,
  )
  if (nothingAtAll && !search?.value && appliedCount(facets?.selection ?? {}) === 0) return null
  const selection = facets?.selection ?? {}
  const shared = facets && { ...facets, list: merged.list }
  return (
    <>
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
        {shared && (
          <FacetMenuControl
            facets={shared}
            rows={merged.rows}
            menu={menu}
            trigger={narrow ? 'icon' : 'filter'}
          />
        )}
        {flat && <FlatDisplay flat={flat} />}
        {display}
      </div>
      {shared && appliedCount(selection) > 0 && <FacetChipRow facets={shared} menu={menu} />}
    </>
  )
}

/** The index/list archetype. Single-list mode (the pilot,
    `/admin/knowledge-digests`) is a header carrying the primary action, an
    optional views row and search, Filter and Display toolbar, and one table body that renders one of the six view states
    or the ready rows. Sections mode stacks titled `IndexSection`s under one
    header, for pages that inventory more than one kind of thing. */
export function IndexPage<T>(props: IndexPageProps<T>) {
  const { header, tabs, views, primaryAction, secondaryAction, intro, notice, nav, children } =
    props
  const host = usePaneHost()
  const primary =
    header.primaryAction ??
    (primaryAction ? <PrimaryActionButton action={primaryAction} /> : undefined)
  return withSideNav(
    nav,
    <>
      <div className="index-page" data-in-pane={host ? '' : undefined}>
        <PageHeader
          {...header}
          primaryAction={primary}
          secondaryAction={
            header.secondaryAction ??
            (secondaryAction ? (
              <ActionButton action={secondaryAction} variant="secondary" />
            ) : undefined)
          }
        />
        {tabs}
        {views}
        {host ? null : intro}
        {notice}
        {/* The key, not its value: `sections={undefined}` (a page whose
            sections are still loading) is sections mode, not a single list
            with no query. */}
        {'sections' in props ? (
          <SectionsBody sections={props.sections} toolbar={props.sharedToolbar} />
        ) : (
          <SingleList {...(props as IndexPageSingle<T>)} pagePrimary={primary} />
        )}
      </div>
      {children}
    </>,
  )
}

function SectionsBody({ sections, toolbar }: { sections: ReactNode; toolbar?: SharedToolbar }) {
  if (!toolbar) return <>{sections}</>
  const { flat } = toolbar
  const { picked, isDefault } = orderingCompare(flat)
  const state: SharedState = {
    term: toolbar.search?.value ?? '',
    selection: toolbar.facets?.selection ?? {},
    sections: toolbar.sections,
    compare: !isDefault && picked ? (a, b) => picked.compare(a, b) : undefined,
  }
  const byKind = isKindGrouping(flat, flat?.grouping)
  return (
    <SharedToolbarProvider value={state}>
      <SharedToolbarRow toolbar={toolbar} />
      {byKind || !flat ? sections : <FlatBody flat={flat} state={state} />}
    </SharedToolbarProvider>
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
  pagePrimary,
}: IndexPageSingle<T> & { pagePrimary?: ReactNode }) {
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
  const searched = searchRows(all, search)
  const rows = facets ? applyFacets(searched, facets.list, facets.selection) : searched
  const narrowed = term.trim() !== '' || (facets ? appliedCount(facets.selection) > 0 : false)
  const state = deriveState(query, rows, narrowed, search?.server === true && term.trim() !== '')
  const clear = () => {
    if (search && term !== '') search.onChange('')
    if (facets && appliedCount(facets.selection) > 0) facets.onChange({})
  }
  const showCards = !display && cards && cards.switchable !== false
  const controlled = cards?.view !== undefined
  const shownView = cards?.view ?? view
  const chooseView = (next: IndexView) => {
    if (!controlled) setView(next)
    writeView(cards?.storageKey, next)
    cards?.onViewChange?.(next)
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
          {display}
          {filter}
          {showCards && (
            <div className="index-toolbar__end">
              <ViewSwitch view={shownView} onChange={chooseView} />
            </div>
          )}
        </div>
      )}
      {facets && (narrowed || appliedCount(facets.selection) > 0) && (
        <div className="tw:mb-3 tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-x-4 tw:gap-y-2">
          <FacetChipRow facets={facets} menu={menu} />
          {facets.noun && (
            <span className="fbar__count" role="status" aria-live="polite">
              {state === 'loading' ? '' : countText(rows.length, all.length, facets.noun)}
            </span>
          )}
        </div>
      )}
      {body.results ? (
        <IndexResults
          {...body}
          emptyAction={body.emptyAction ?? pagePrimary}
          onClear={narrowed ? clear : undefined}
          rows={rows}
          state={state}
        />
      ) : (
        <IndexBody
          {...body}
          emptyAction={'emptyAction' in body ? body.emptyAction : pagePrimary}
          onClear={narrowed ? clear : undefined}
          rows={rows}
          state={state}
          view={cards ? shownView : 'table'}
          card={cards?.card}
        />
      )}
    </>
  )
}
