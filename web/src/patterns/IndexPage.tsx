import { Button, DropdownMenu, SearchInput, TooltipProvider } from '@keboola/design'
import { ChevronDown } from '@keboola/design/icons'
import { Fragment, useEffect, useId, useRef, useState, type ReactNode, type RefObject } from 'react'
import { AppliedFilters } from './AppliedFilters'
import { useElementWidth } from './useElementWidth'
import { appliedCount, type Facet, type FacetSelection } from './facets'
import {
  mergeFacets,
  SharedToolbarProvider,
  type SharedSection,
  type SharedState,
} from './sharedToolbar'
import { FacetChipRow, FacetMenuControl, type ListFacets } from './facetBar'
import { useFacetMenu } from './FacetFilter'
import type { CardContext, Column, IndexBodyProps, IndexResultsProps, IndexView } from './IndexBody'
import type { IndexDisplay } from './indexDisplay'
import { useLookNext } from './look'
import type { IndexAsk } from './AskSearch'
import { IndexLayoutContext } from './indexLayout'
import { computeSingle, drawnSearch, isServerSearch, SingleList } from './indexSingle'
import {
  focusActiveTab,
  IndexViewTabs,
  viewsHeading,
  type IndexViewsModel,
  type ViewEditor,
} from './indexViews'
import { usePaneHost } from './PaneHost'
import { matchesAllTerms } from './quickFilter'
import { PageHeader, type PageHeaderProps } from './PageHeader'
import { SidePanel, tooltipHoldsEscape, type SidePanelBar } from './SidePanel'
import { withSideNav } from './SideNavPage'
import type { StateMessage } from './StateView'
import { FlatBody, FlatDisplay, isKindGrouping, orderingCompare, type FlatList } from './sharedFlat'
import { useNarrow } from './useNarrow'

export interface IndexMore {
  busy: boolean
  auto?: boolean
  error?: boolean
  onLoad: () => void
}

export interface QueryLike<T> {
  data?: T
  isPending: boolean
  isError: boolean
  error?: unknown
  total?: number
  truncated?: boolean
  more?: IndexMore
  narrowed?: boolean
  stale?: boolean
  refetch?: () => unknown
}

interface IndexSearchBase {
  label: string
  placeholder?: string
  value: string
  onChange: (v: string) => void
  onClear?: () => void
}

export interface IndexSearchLocal<T> extends IndexSearchBase {
  searchText: (row: T) => string | string[]
  server?: never
}

export interface IndexSearchDrawn {
  inputRef: RefObject<HTMLInputElement | null>
  filtered?: boolean
}

export interface IndexSearchServer extends IndexSearchBase {
  server: true
  searchText?: never
  /** The term the shown rows were fetched for, while a new one waits to reach the URL. */
  fetchedFor?: string
  debounce?: { maxLength: number }
  drawn?: IndexSearchDrawn
}

export type IndexSearch<T> = IndexSearchLocal<T> | IndexSearchServer

export function searchRows<T>(rows: T[], search: IndexSearch<T> | undefined): T[] {
  if (!search || search.server || search.value.trim() === '') return rows
  const { searchText, value } = search
  return rows.filter((row) => matchesAllTerms(searchText(row), value))
}

export type IndexServerSearch = IndexSearchServer

export type IndexHeader = Omit<PageHeaderProps, 'title' | 'count'> & {
  title: string
  count?: ReactNode | 'auto'
}

export type PageAction = {
  label: string
  hint?: string
  group?: string
  icon?: ReactNode
  tourAnchor?: string
} & ({ onClick: () => void } | { href: string })

export type PrimaryAction = PageAction | { label: string; menu: PageAction[]; tourAnchor?: string }

export interface SharedToolbar {
  search?: { label: string; placeholder?: string; value: string; onChange: (v: string) => void }
  facets?: { label: string; selection: FacetSelection; onChange: (s: FacetSelection) => void }
  sections: SharedSection<unknown>[]
  display?: ReactNode
  flat?: FlatList<unknown>
}

export interface IndexAside {
  open: boolean
  label: string
  onClose: () => void
  content: ReactNode
  title: string
  subtitle?: ReactNode
  lead?: ReactNode
  footer?: ReactNode
  bar?: SidePanelBar
  bare?: boolean
  focusKey?: string | null
  holdFocus?: boolean
}

export interface IndexAsideLegacy {
  open: boolean
  label: string
  docked: ReactNode
  panel: ReactNode
  onDockedChange?: (docked: boolean) => void
}

export interface IndexPageBase {
  header: IndexHeader
  /** The section's tab strip (`SectionTabs`), fed by `sectionTabsFor(bootstrap,
      path)` — rendered directly after the header, exactly as `_admin_tabs.html`
      sits under the Jinja twin's hero. Omitted (not merely empty) on a page
      below its section's lenses, e.g. a detail page. */
  tabs?: ReactNode
  views?: ReactNode
  viewsModel?: IndexViewsModel
  primaryAction?: PrimaryAction
  secondaryAction?: PageAction
  narrowQuery?: string
  intro?: ReactNode
  /** A page-level strip above the list(s) — e.g. a `Note` warning. */
  notice?: ReactNode
  aside?: IndexAside | IndexAsideLegacy
  nav?: ReactNode
  children?: ReactNode // dialogs (ConfirmAction, the page's edit dialog) and toasts
}

/** Offers a Table / Cards switch in the toolbar. `card` renders one record's
    content; the row actions render in the card's footer, so a page supplies
    one `rowActions` for both views. A card that declares `(row, { actions })`
    receives quiet row actions instead and places them itself. */
export interface IndexCards<T> {
  card: (row: T, context: CardContext) => ReactNode
  /** Remembers the viewer's choice in this browser (per page); a missing or
      blocked `localStorage` just falls back to `defaultView`. */
  storageKey?: string
  /** The view shown until the viewer picks one — `'cards'` for a page whose
      legacy twin was a card grid. Defaults to `'table'`. */
  defaultView?: IndexView
  switchable?: boolean
  view?: IndexView
  onViewChange?: (view: IndexView) => void
  className?: string
}

type IndexBodyMessages<T> = Omit<IndexBodyProps<T>['messages'], 'empty' | 'nothingFound'> & {
  empty: ReactNode | StateMessage
  nothingFound?: ReactNode | StateMessage
  nothingFoundExtra?: ReactNode
  emptyBlock?: ReactNode
}

export type IndexListBody<T> = Omit<
  IndexBodyProps<T>,
  'rows' | 'state' | 'view' | 'card' | 'messages' | 'columns'
> & {
  columns: Column<T>[] | ((shown: T[]) => Column<T>[])
  messages: IndexBodyMessages<T>
  results?: never
}

export type IndexResultsBody<T> = Omit<IndexResultsProps<T>, 'onClear' | 'messages'> & {
  messages: IndexBodyMessages<T>
  groups?: never
  columns?: never
}

export interface IndexPageSingle<T> {
  query: QueryLike<T[]>
  search?: IndexSearch<T> | IndexServerSearch
  filter?: ReactNode
  facets?: ListFacets<T> & {
    noun?: string
    filtersLead?: string
    relaxSkip?: (facet: Facet<T>) => boolean
    onRelax?: (selection: FacetSelection) => void
    onClearAll?: () => void
  }
  display?: ReactNode | IndexDisplay<T>
  cards?: IndexCards<T>
  renderStep?: number
  chrome?: 'full' | 'none'
  beforeBody?: ReactNode
  ask?: IndexAsk
  body: IndexListBody<T> | IndexResultsBody<T>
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
  searchRef?: RefObject<HTMLInputElement | null>
}

export type IndexPageProps<T> = IndexPageBase & (IndexPageSingle<T> | IndexPageSections)

function ActionButton({
  action,
  variant,
}: {
  action: PageAction
  variant: 'primary' | 'secondary'
}) {
  if ('href' in action) {
    return (
      <Button asChild variant={variant} data-tour={action.tourAnchor}>
        <a href={action.href} title={action.hint}>
          {action.label}
        </a>
      </Button>
    )
  }
  return (
    <Button
      type="button"
      variant={variant}
      title={action.hint}
      onClick={action.onClick}
      data-tour={action.tourAnchor}
    >
      {action.label}
    </Button>
  )
}

function menuRuns(menu: readonly PageAction[]) {
  const runs: { group?: string; items: { item: PageAction; i: number }[] }[] = []
  menu.forEach((item, i) => {
    const last = runs[runs.length - 1]
    if (last && last.group === item.group) last.items.push({ item, i })
    else runs.push({ group: item.group, items: [{ item, i }] })
  })
  return runs
}

export function PrimaryActionButton({ action }: { action: PrimaryAction }) {
  const menuId = useId()
  if (!('menu' in action)) return <ActionButton action={action} variant="primary" />
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button type="button" variant="primary" data-tour={action.tourAnchor}>
          {action.label}
          <ChevronDown aria-hidden size={16} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end" className="page-action-menu">
        {menuRuns(action.menu).map((run, r) => {
          const items = run.items.map(({ item, i }) => {
            const hintId = item.hint ? `${menuId}-hint-${i}` : undefined
            const body = (
              <>
                {item.icon}
                <span className="page-action-menu__text">
                  <span>{item.label}</span>
                  {item.hint && (
                    <span className="page-action-menu__hint" aria-hidden id={hintId}>
                      {item.hint}
                    </span>
                  )}
                </span>
              </>
            )
            return 'href' in item ? (
              <DropdownMenu.Item
                key={item.label}
                asChild
                className="page-action-menu__item"
                aria-describedby={hintId}
              >
                <a href={item.href}>{body}</a>
              </DropdownMenu.Item>
            ) : (
              <DropdownMenu.Item
                key={item.label}
                className="page-action-menu__item"
                aria-describedby={hintId}
                onSelect={item.onClick}
              >
                {body}
              </DropdownMenu.Item>
            )
          })
          if (run.group === undefined) return <Fragment key={`run-${r}`}>{items}</Fragment>
          const labelId = `${menuId}-group-${r}`
          return (
            <Fragment key={`run-${r}`}>
              {r > 0 && <DropdownMenu.Separator />}
              <DropdownMenu.Group aria-labelledby={labelId}>
                <DropdownMenu.Label id={labelId}>{run.group}</DropdownMenu.Label>
                {items}
              </DropdownMenu.Group>
            </Fragment>
          )
        })}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

function SharedToolbarRow({ toolbar, slices }: { toolbar: SharedToolbar; slices?: ReactNode }) {
  const menu = useFacetMenu()
  const narrow = useNarrow()
  const lookNext = useLookNext()
  const { search, facets, sections, display, flat } = toolbar
  const merged = mergeFacets(sections)
  const sliceRow = slices ? (
    <div className="index-toolbar" data-slices="">
      {slices}
    </div>
  ) : null
  if (!search && !facets && !display && !flat) return sliceRow
  const nothingAtAll = sections.every(
    (s) => !s.isPending && !s.isError && (s.rows?.length ?? 0) === 0,
  )
  if (nothingAtAll && !search?.value && appliedCount(facets?.selection ?? {}) === 0) return sliceRow
  const selection = facets?.selection ?? {}
  const shared = facets && { ...facets, list: merged.list }
  return (
    <>
      <div className="index-toolbar" data-slices={slices ? '' : undefined}>
        {slices}
        {search && (
          <SearchInput
            type="search"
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
      {shared &&
        (lookNext ? (
          <AppliedFilters
            chips={<FacetChipRow facets={shared} menu={menu} />}
            hasChips={appliedCount(selection) > 0}
          />
        ) : (
          appliedCount(selection) > 0 && <FacetChipRow facets={shared} menu={menu} />
        ))}
    </>
  )
}

/** The index/list archetype. Single-list mode (the pilot,
    `/admin/knowledge-digests`) is a header carrying the primary action, an
    optional views row and search, Filter and Display toolbar, and one table body that renders one of the six view states
    or the ready rows. Sections mode stacks titled `IndexSection`s under one
    header, for pages that inventory more than one kind of thing. */
export function IndexPage<T>(props: IndexPageProps<T>) {
  const {
    header,
    tabs,
    views,
    viewsModel,
    primaryAction,
    secondaryAction,
    narrowQuery,
    intro,
    notice,
    aside,
    nav,
    children,
  } = props
  const host = usePaneHost()
  const lookNext = useLookNext()
  const narrow = useNarrow(narrowQuery)
  const menu = useFacetMenu()
  const searchRef = useRef<HTMLInputElement | null>(null)
  const [editor, setEditor] = useState<ViewEditor>(null)
  const [frame, setFrame] = useState<HTMLDivElement | null>(null)
  const width = useElementWidth(frame)
  const phone = useNarrow()
  const docked =
    Boolean(aside?.open) && !host && !phone && (frame === null || width >= ASIDE_DOCK_MIN)
  const legacy = aside && 'docked' in aside ? aside : undefined
  const onDockedChange = legacy?.onDockedChange
  useEffect(() => {
    onDockedChange?.(docked)
  }, [docked, onDockedChange])
  const single = 'sections' in props ? undefined : (props as IndexPageSingle<T>)
  const sharedToolbar = 'sections' in props ? (props as IndexPageSections).sharedToolbar : undefined
  const slicesInToolbar =
    lookNext && Boolean(single || sharedToolbar) && Boolean(viewsModel || views)
  const slices = slicesInToolbar ? (
    viewsModel ? (
      <IndexViewTabs model={viewsModel} setEditor={setEditor} />
    ) : (
      views
    )
  ) : undefined
  const model = single ? computeSingle(single) : undefined
  const heading = viewsModel ? viewsHeading(viewsModel) : undefined
  const title = header.title
  const lede = heading?.lede
  const sectionsSearchRef = 'sections' in props ? (props as IndexPageSections).searchRef : undefined
  const shortcuts = Boolean(
    single && (viewsModel || (single.search && isServerSearch(single.search))),
  )
  const drawn = drawnSearch(single?.search)
  const activeSearchRef = drawn ? drawn.inputRef : shortcuts ? searchRef : sectionsSearchRef
  const v2 = aside && 'content' in aside ? aside : undefined
  useAsideKeys({
    docked: docked && v2 !== undefined,
    onClose: v2?.onClose,
    searchRef: activeSearchRef,
    menu: shortcuts && single?.facets ? menu : undefined,
  })
  useFocusReturn(frame, Boolean(v2?.open), activeSearchRef)
  const asideRef = useRef<HTMLElement | null>(null)
  useAsideFocus(asideRef, docked && v2 !== undefined, v2?.focusKey, v2?.holdFocus === true)
  const list = (
    <div className="index-page" data-in-pane={host ? '' : undefined}>
      <PageHeader
        {...header}
        title={title}
        count={header.count === 'auto' ? model?.count : header.count}
        subtitle={
          header.subtitle ??
          (lede ? (
            <span className="index-lede" title={heading?.tooltip}>
              {lede}
            </span>
          ) : undefined)
        }
        primaryAction={
          header.primaryAction ??
          (primaryAction && !editor ? <PrimaryActionButton action={primaryAction} /> : undefined)
        }
        secondaryAction={
          header.secondaryAction ??
          (secondaryAction ? (
            <ActionButton action={secondaryAction} variant="secondary" />
          ) : undefined)
        }
      />
      {tabs}
      {slicesInToolbar ? null : viewsModel ? (
        <IndexViewTabs model={viewsModel} setEditor={setEditor} />
      ) : (
        views
      )}
      {host ? null : intro}
      {notice}
      {single ? (
        <SingleList
          single={single}
          model={model!}
          title={title}
          viewsModel={viewsModel}
          editor={editor}
          setEditor={(next) => {
            setEditor(next)
            if (next === null) focusActiveTab()
          }}
          menu={menu}
          searchRef={shortcuts && !drawn ? searchRef : undefined}
          slices={slices}
          pagePrimary={
            header.primaryAction ??
            (primaryAction ? <PrimaryActionButton action={primaryAction} /> : undefined)
          }
        />
      ) : (
        'sections' in props && (
          <SectionsBody sections={props.sections} toolbar={props.sharedToolbar} slices={slices} />
        )
      )}
    </div>
  )
  const layout = { docked, narrow, compact: docked || narrow, width }
  const panel = v2 && (
    <SidePanel
      docked={docked}
      open={v2.open}
      onOpenChange={(open) => {
        if (!open) v2.onClose()
      }}
      title={v2.title}
      subtitle={v2.subtitle}
      lead={v2.lead}
      footer={v2.footer}
      bar={v2.bar}
    >
      {v2.content}
    </SidePanel>
  )
  if (!aside)
    return withSideNav(
      nav,
      <TooltipProvider>
        <IndexLayoutContext.Provider value={layout}>
          {list}
          {children}
        </IndexLayoutContext.Provider>
      </TooltipProvider>,
    )
  return withSideNav(
    nav,
    <TooltipProvider>
      <IndexLayoutContext.Provider value={layout}>
        <div ref={setFrame} className={docked ? 'index-page-frame is-docked' : 'index-page-frame'}>
          <div className="index-page-frame__list">{list}</div>
          {docked && (
            <aside
              ref={asideRef}
              className="index-page-frame__aside"
              aria-label={aside.label}
              tabIndex={v2 ? -1 : undefined}
            >
              {legacy ? legacy.docked : panel}
            </aside>
          )}
        </div>
        {!docked && aside.open && (legacy ? legacy.panel : panel)}
        {children}
      </IndexLayoutContext.Provider>
    </TooltipProvider>,
  )
}

const ASIDE_DOCK_MIN = 1100

function SectionsBody({
  sections,
  toolbar,
  slices,
}: {
  sections: ReactNode
  toolbar?: SharedToolbar
  slices?: ReactNode
}) {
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
      <SharedToolbarRow toolbar={toolbar} slices={slices} />
      {byKind || !flat ? sections : <FlatBody flat={flat} state={state} />}
    </SharedToolbarProvider>
  )
}

function isTyping(target: HTMLElement | null) {
  return (
    target?.isContentEditable === true ||
    ['INPUT', 'TEXTAREA', 'SELECT'].includes(target?.tagName ?? '') ||
    target?.closest('[role="menu"], [role="dialog"], [role="listbox"]') != null
  )
}

const OVERLAY_SELECTOR = [
  '[role="dialog"]',
  '[role="alertdialog"]',
  '[role="menu"]',
  '[role="listbox"]',
]
  .map((role) => `${role}[data-state="open"]`)
  .join(', ')

function useAsideKeys({
  docked,
  onClose,
  searchRef,
  menu,
}: {
  docked: boolean
  onClose?: () => void
  searchRef?: { current: HTMLInputElement | null }
  menu?: { setOpen: (open: boolean) => void }
}) {
  const latest = useRef({ docked, onClose, searchRef, menu })
  latest.current = { docked, onClose, searchRef, menu }
  const tooltipEscape = useRef<KeyboardEvent | null>(null)
  useEffect(() => {
    const onTooltipKey = (event: KeyboardEvent) => {
      if (tooltipHoldsEscape(event, null)) tooltipEscape.current = event
    }
    const onKey = (event: KeyboardEvent) => {
      const { docked, onClose, searchRef, menu } = latest.current
      const prevented = event.defaultPrevented && event !== tooltipEscape.current
      if (prevented || event.metaKey || event.ctrlKey || event.altKey) return
      if (isTyping(event.target as HTMLElement | null)) return
      if (document.querySelector(OVERLAY_SELECTOR)) return
      if (event.key === 'Escape' && docked && onClose) {
        event.preventDefault()
        onClose()
        return
      }
      if (event.key === '/' && searchRef?.current) {
        event.preventDefault()
        searchRef.current.focus()
        return
      }
      if ((event.key === 'f' || event.key === 'F') && menu) {
        event.preventDefault()
        menu.setOpen(true)
      }
    }
    window.addEventListener('keydown', onTooltipKey, true)
    document.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onTooltipKey, true)
      document.removeEventListener('keydown', onKey)
    }
  }, [])
}

function useAsideFocus(
  asideRef: { current: HTMLElement | null },
  docked: boolean,
  key: string | null | undefined,
  hold: boolean,
) {
  const latest = useRef({ hold })
  latest.current = { hold }
  useEffect(() => {
    if (!docked || !key || latest.current.hold) return
    asideRef.current?.focus({ preventScroll: true })
  }, [asideRef, docked, key])
}

function useFocusReturn(
  frame: HTMLElement | null,
  open: boolean,
  fallback?: { current: HTMLElement | null },
) {
  const target = useRef<HTMLElement | null>(null)
  const wasOpen = useRef(false)
  useEffect(() => {
    if (open)
      target.current =
        frame?.querySelector<HTMLElement>('.is-selected [data-card-title]') ?? target.current
  })
  useEffect(() => {
    if (wasOpen.current && !open) {
      const el = target.current?.isConnected ? target.current : fallback?.current
      if (el && (!document.activeElement || document.activeElement === document.body))
        el.focus({ preventScroll: true })
      target.current = null
    }
    wasOpen.current = open
  }, [open, fallback])
}
