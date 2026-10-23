import { Button, SearchInput, ToggleGroup } from '@keboola/design'
import { LayoutGrid, Menu } from '@keboola/design/icons'
import { useContext, useState, type ReactNode, type RefObject } from 'react'
import { DebouncedSearchInput } from './DebouncedSearchInput'
import { DisplayMenu } from './DisplayMenu'
import { FacetChips, useFacetMenu } from './FacetFilter'
import { FacetChipRow, FacetMenuControl, type ListFacets } from './facetBar'
import {
  applyFacets,
  appliedCount,
  countText,
  relaxSuggestion,
  type FacetSelection,
} from './facets'
import {
  buildGroups,
  displayMenuProps,
  displayNotes,
  isStructuredDisplay,
  layoutView,
  pickedGrouping,
  pickedOrdering,
  sortRows,
  type IndexDisplay,
} from './indexDisplay'
import { IndexBody, IndexResults, type Column, type IndexGroup, type IndexView } from './IndexBody'
import { matchesAllTerms } from './quickFilter'
import type { IndexPageSingle, IndexSearch, IndexServerSearch, QueryLike } from './IndexPage'
import { IndexLayoutContext } from './indexLayout'
import type { IndexViewsModel, SetViewEditor, ViewEditor } from './indexViews'
import { focusActiveTab } from './indexViews'
import { LoadMoreOnScroll } from './LoadMoreOnScroll'
import { usePaneHost } from './PaneHost'
import { isStateMessage, StateView, type StateMessage, type ViewState } from './StateView'
import { ViewBar } from './ViewBar'

export interface SingleModel<T> {
  all: T[]
  rows: T[]
  state: ViewState | 'ready'
  narrowed: boolean
  count: ReactNode
  term: string
  display: IndexDisplay<T> | undefined
}

export const isServerSearch = <T,>(
  search: IndexSearch<T> | IndexServerSearch | undefined,
): search is IndexServerSearch => search !== undefined && search.server === true

function structuredOf<T>(display: IndexPageSingle<T>['display']): IndexDisplay<T> | undefined {
  return isStructuredDisplay<T>(display) ? display : undefined
}

function deriveState<T>(
  query: QueryLike<T[]>,
  rows: T[],
  narrowed: boolean,
  serverTerm: boolean,
): ViewState | 'ready' {
  if (query.isPending) return 'loading'
  if (query.isError) return 'failed'
  if ((query.data ?? []).length === 0)
    return serverTerm || query.narrowed === true ? 'nothing_found' : 'empty'
  if (narrowed && rows.length === 0) return 'nothing_found'
  return 'ready'
}

export function computeSingle<T>(single: IndexPageSingle<T>): SingleModel<T> {
  const { query, search, facets } = single
  const display = structuredOf(single.display)
  const all = query.data ?? []
  const term = search?.value ?? ''
  const termed = term.trim() !== ''
  const server = isServerSearch(search)
  const searched =
    search && !server && termed
      ? all.filter((r) => matchesAllTerms(search.searchText(r), term))
      : all
  const faceted = facets ? applyFacets(searched, facets.list, facets.selection) : searched
  const rows = display ? sortRows(faceted, display) : faceted
  const facetsApplied = facets ? appliedCount(facets.selection) > 0 : false
  const narrowed = termed || facetsApplied
  const state = deriveState(query, rows, narrowed, server && termed)
  const clientNarrowed = facetsApplied || (!server && termed)
  const truncated = query.truncated === true
  const base = query.total ?? (truncated ? undefined : all.length)
  let count: ReactNode
  if (state === 'loading' || state === 'failed' || query.stale === true) count = undefined
  else if (clientNarrowed && truncated) count = `${rows.length}+`
  else if (clientNarrowed && base !== undefined && base !== rows.length)
    count = `${rows.length} of ${base}`
  else if (truncated && base === undefined) count = `${rows.length}+`
  else count = base ?? rows.length
  return { all, rows, state, narrowed, count, term, display }
}

const VIEW_KEY_PREFIX = 'agnes.indexView:'

const VIEWS: { value: IndexView; label: string; icon: ReactNode }[] = [
  { value: 'table', label: 'Table view', icon: <Menu aria-hidden size={16} /> },
  { value: 'cards', label: 'Cards view', icon: <LayoutGrid aria-hidden size={16} /> },
]

const isView = (v: string): v is IndexView => VIEWS.some((option) => option.value === v)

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
    return
  }
}

function ViewSwitch({ view, onChange }: { view: IndexView; onChange: (v: IndexView) => void }) {
  return (
    <ToggleGroup
      type="single"
      size="small"
      className="index-view"
      aria-label="View"
      value={view}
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

const plural = (n: number, noun: string) => `${n} ${noun}${n === 1 ? '' : 's'}`

const withAction = (state: StateMessage, action: ReactNode): StateMessage =>
  state.action || !action ? state : { ...state, action }

const asState = (value: ReactNode | StateMessage): StateMessage =>
  isStateMessage(value) ? value : { message: value }

function nothingFoundState<T>(
  single: IndexPageSingle<T>,
  model: SingleModel<T>,
  title: string,
): StateMessage {
  const { search, facets, query } = single
  const { nothingFound: custom, nothingFoundExtra: extra } = single.body.messages
  if (custom !== undefined && extra === undefined) return asState(custom)
  const termed = model.term.trim() !== ''
  const searched =
    search && !isServerSearch(search) && termed
      ? model.all.filter((r) => matchesAllTerms(search.searchText(r), model.term))
      : model.all
  const suggestion = facets
    ? relaxSuggestion(searched, facets.list, facets.selection, facets.relaxSkip)
    : undefined
  const noun = facets?.noun ?? 'row'
  const truncated = query.truncated === true
  const where = truncated
    ? ` among the first ${model.all.length} in ${title}`
    : title
      ? ` in ${title}`
      : ''
  const lead = termed
    ? `Nothing matches “${model.term.trim()}”`
    : (facets?.filtersLead ?? 'Nothing matches these filters')
  const tail = truncated
    ? (query.more?.auto ?? true) && query.more
      ? ' Looking through the rest…'
      : ' Load more to look further.'
    : ''
  const message = suggestion
    ? `${lead}${where}. Removing ${suggestion.label} would show ${plural(suggestion.total, noun)}.`
    : `${lead}${where}.${tail}`
  const applied = facets ? appliedCount(facets.selection) : 0
  const hasAction = Boolean(suggestion) || termed || applied > 0 || extra !== undefined
  if (custom !== undefined) {
    const base = asState(custom)
    return {
      message: base.message,
      action: (
        <span className="index-nothing__actions">
          {base.action}
          {extra}
        </span>
      ),
    }
  }
  return {
    message,
    action: hasAction ? (
      <span className="index-nothing__actions">
        {suggestion && facets && (
          <Button
            type="button"
            variant="primary"
            size="small"
            onClick={() => (facets.onRelax ?? facets.onChange)(suggestion.selection)}
          >
            Remove {suggestion.label}
          </Button>
        )}
        {termed && search && (
          <Button
            type="button"
            variant="secondary"
            size="small"
            onClick={() => (search.onClear ? search.onClear() : search.onChange(''))}
          >
            Clear search
          </Button>
        )}
        {applied > 0 && facets && (
          <Button
            type="button"
            variant="secondary"
            size="small"
            onClick={() => (facets.onClearAll ? facets.onClearAll() : facets.onChange({}))}
          >
            Clear all filters
          </Button>
        )}
        {extra}
      </span>
    ) : undefined,
  }
}

function selectionKey(selection: FacetSelection | undefined) {
  return JSON.stringify(selection ?? {})
}

export interface SingleListProps<T> {
  single: IndexPageSingle<T>
  model: SingleModel<T>
  title: string
  viewsModel?: IndexViewsModel
  editor: ViewEditor
  setEditor: SetViewEditor
  menu: ReturnType<typeof useFacetMenu>
  searchRef?: RefObject<HTMLInputElement | null>
  pagePrimary?: ReactNode
}

export function SingleList<T>({
  single,
  model,
  title,
  viewsModel,
  editor,
  setEditor,
  menu,
  searchRef,
  pagePrimary,
}: SingleListProps<T>) {
  const { query, search, filter, cards, body, renderStep } = single
  const host = usePaneHost()
  const layout = useContext(IndexLayoutContext)
  const [view, setView] = useState<IndexView>(() =>
    cards
      ? host
        ? 'cards'
        : cards.switchable === false
          ? (cards.defaultView ?? 'table')
          : readView(cards.storageKey, cards.defaultView ?? 'table')
      : 'table',
  )
  const [reveal, setReveal] = useState<{ key: string; count: number }>({ key: '', count: 0 })
  const { all, state, term, display } = model
  const clearAll = () => {
    if (search && term !== '') search.onChange('')
    if (facets && appliedCount(facets.selection) > 0) facets.onChange({})
  }
  const showCards = !single.display && cards && cards.switchable !== false
  const controlled = cards?.view !== undefined
  const chosenView = cards?.view ?? view
  const fromLayout = layoutView(display)
  const shownView: IndexView = !cards
    ? 'table'
    : fromLayout !== undefined
      ? layout.narrow
        ? 'cards'
        : fromLayout
      : chosenView
  const chooseView = (next: IndexView) => {
    if (!controlled) setView(next)
    writeView(cards?.storageKey, next)
    cards?.onViewChange?.(next)
  }
  const scopeKey = [
    term,
    selectionKey(single.facets?.selection),
    viewsModel?.activeId ?? '',
    display?.grouping?.value ?? '',
    display?.ordering?.value ?? '',
  ].join('|')
  const shown = renderStep
    ? reveal.key === scopeKey
      ? reveal.count
      : renderStep
    : model.rows.length
  const drawn = renderStep ? model.rows.slice(0, shown) : model.rows
  const grouping = display ? pickedGrouping(display) : undefined
  const groups = grouping ? buildGroups(drawn, grouping) : undefined
  const triggerKind = layout.narrow ? 'icon' : 'filter'
  const server = isServerSearch(search)
  const editing = editor !== null
  const facets: (ListFacets<T> & { noun?: string }) | undefined = single.facets && {
    ...single.facets,
    onChange: (next) =>
      editing ? single.facets?.onChange(next, { editing: true }) : single.facets?.onChange(next),
  }
  const applied = facets ? appliedCount(facets.selection) : 0
  const bare = single.chrome === 'none'
  const hideToolbar =
    bare ||
    (Boolean(viewsModel) &&
      (editing || (single.chrome === undefined && state === 'empty' && !model.narrowed)))
  const displayNode = (compact: boolean): ReactNode =>
    display ? (
      <DisplayMenu {...displayMenuProps(display)} compact={compact} />
    ) : (
      (single.display as ReactNode)
    )
  const searchNode = search ? (
    server ? (
      <div className="fbar__search" role="search">
        <DebouncedSearchInput
          q={search.value}
          label={search.label}
          placeholder={search.placeholder ?? ''}
          inputRef={searchRef}
          onCommit={search.onChange}
        />
      </div>
    ) : (
      <SearchInput
        ref={searchRef}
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
    )
  ) : null

  const saved = viewsModel?.saved
  const activeSaved = saved?.views.find((v) => v.id === viewsModel?.activeId)
  const savedNote = typeof saved?.note === 'function' ? saved.note(editor) : (saved?.note ?? null)
  const notes = [
    editor?.mode === 'edit' && saved?.changed ? 'Includes changes you have not saved yet' : null,
    savedNote,
    ...(display ? displayNotes(display) : []),
    term.trim() !== ''
      ? editor
        ? `Search “${term.trim()}” is not saved`
        : 'Search is not saved'
      : null,
  ].filter(Boolean)
  const note = notes.length > 0 ? notes.join(' · ') : null
  const canSave = Boolean(saved) && viewsModel?.canSave !== false
  const actionsOpen = canSave && Boolean(saved?.changed) && !editor
  const viewBar = viewsModel ? (
    <ViewBar
      editing={saved ? editor : null}
      takenNames={saved?.views.map((v) => v.name) ?? []}
      hasChips={applied > 0}
      chips={
        facets && (
          <FacetChips
            facets={facets.list}
            selection={facets.selection}
            onChange={facets.onChange}
            onEdit={menu.openAt}
            clearAll={!editor}
          />
        )
      }
      note={note}
      emptyHint="No filters yet. Use Filter to add some."
      actions={
        saved
          ? {
              open: actionsOpen,
              onSaveAs: () => setEditor({ mode: 'create' }),
              onSave: activeSaved ? () => saved.onUpdate(activeSaved.id) : undefined,
              onReset: activeSaved && saved.onReset ? saved.onReset : undefined,
            }
          : null
      }
      filter={facets && <FacetMenuControl facets={facets} rows={all} menu={menu} trigger="add" />}
      tools={displayNode(true)}
      narrow={layout.narrow}
      onCancel={() => {
        setEditor(null)
        focusActiveTab()
      }}
      onSubmit={(draft) => {
        if (!saved || !editor) return
        if (editor.mode === 'create') saved.onCreate(draft)
        else saved.onUpdate(editor.view.id, draft)
        setEditor(null)
        focusActiveTab()
      }}
      onDelete={
        editor?.mode === 'edit' && saved?.onDelete
          ? () => {
              saved.onDelete?.(editor.view.id)
              setEditor(null)
              focusActiveTab()
            }
          : undefined
      }
    />
  ) : null

  const more = query.more
  const truncated = query.truncated === true
  const emptyLike = state === 'empty' || state === 'nothing_found'
  const needsFooter = state === 'ready' && (drawn.length < model.rows.length || truncated)
  const orderLabel = display ? pickedOrdering(display)?.label : undefined
  const noun = single.facets?.noun ? `${single.facets.noun}s` : 'rows'
  const autoLoad = more ? (more.auto ?? true) : false
  const moreError = more?.error && (
    <p className="index-load-footer__error">The next {noun} could not be loaded.</p>
  )
  const footer = needsFooter ? (
    drawn.length < model.rows.length ? (
      <div className="index-load-footer">
        <LoadMoreOnScroll
          key={shown}
          busy={false}
          onLoad={() => setReveal({ key: scopeKey, count: shown + (renderStep ?? 0) })}
        />
      </div>
    ) : (
      <div className="index-load-footer">
        <p className="index-load-footer__text">
          Loaded {all.length}
          {query.total !== undefined ? ` of ${query.total}` : ''}
          {orderLabel ? ` by ${orderLabel.toLowerCase()}` : ''}.
          {applied > 0
            ? autoLoad
              ? ` Filters look at the loaded ${noun}. More load as you scroll.`
              : ` Filters look at the loaded ${noun}. Load more to look further.`
            : ''}
        </p>
        {moreError}
        {more && <LoadMoreOnScroll busy={more.busy} auto={autoLoad} onLoad={more.onLoad} />}
      </div>
    )
  ) : null
  const emptyFooter =
    emptyLike && truncated && more ? (
      <>
        {moreError}
        <LoadMoreOnScroll busy={more.busy} auto={autoLoad} onLoad={more.onLoad} />
      </>
    ) : null

  const { messages } = body
  const loadMessages = {
    loading: messages.loading,
    empty: asState(messages.empty).message,
    failed: messages.failed,
    blocked: messages.blocked,
    notFound: messages.notFound,
  }
  const stateNode = emptyLike ? (
    state === 'empty' && messages.emptyBlock !== undefined ? (
      messages.emptyBlock
    ) : (
      <StateView
        state={state}
        size={model.narrowed ? 'inline' : 'page'}
        {...(state === 'empty'
          ? withAction(
              asState(messages.empty),
              'emptyAction' in body ? body.emptyAction : pagePrimary,
            )
          : withAction(
              nothingFoundState(single, model, title),
              model.narrowed ? (
                <Button type="button" variant="secondary" size="small" onClick={clearAll}>
                  Clear search and filters
                </Button>
              ) : undefined,
            ))}
      />
    )
  ) : null
  const columns: Column<T>[] =
    body.columns === undefined
      ? []
      : typeof body.columns === 'function'
        ? body.columns(drawn)
        : body.columns
  return (
    <>
      {!hideToolbar && (search || filter || facets || single.display || showCards) && (
        <div className="index-toolbar">
          {searchNode}
          {facets && (
            <FacetMenuControl facets={facets} rows={all} menu={menu} trigger={triggerKind} />
          )}
          {displayNode(layout.compact)}
          {filter}
          {showCards && (
            <div className="index-toolbar__end">
              <ViewSwitch view={chosenView} onChange={chooseView} />
            </div>
          )}
        </div>
      )}
      {!bare && viewsModel?.notice}
      {bare
        ? null
        : viewsModel
          ? viewBar
          : facets &&
            model.narrowed && (
              <div className="tw:mb-3 tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-x-4 tw:gap-y-2">
                <FacetChipRow facets={facets} menu={menu} />
                {facets.noun && (
                  <span className="fbar__count" role="status" aria-live="polite">
                    {state === 'loading'
                      ? ''
                      : countText(model.rows.length, query.total ?? all.length, facets.noun)}
                  </span>
                )}
              </div>
            )}
      {single.beforeBody}
      {emptyLike ? (
        <div className="index-state">
          {stateNode}
          {emptyFooter}
          {body.footer}
        </div>
      ) : body.results ? (
        <IndexResults
          results={body.results}
          messages={loadMessages}
          footer={
            footer ? (
              <>
                {body.footer}
                {footer}
              </>
            ) : (
              body.footer
            )
          }
          rows={drawn}
          state={state}
        />
      ) : (
        <IndexBody
          {...body}
          columns={columns}
          messages={loadMessages}
          rows={drawn}
          groups={groups ?? narrowGroups(body.groups, drawn)}
          state={state}
          view={shownView}
          card={cards?.card}
          footer={
            footer ? (
              <>
                {body.footer}
                {footer}
              </>
            ) : (
              body.footer
            )
          }
        />
      )}
    </>
  )
}

function narrowGroups<T>(
  groups: IndexGroup<T>[] | undefined,
  rows: T[],
): IndexGroup<T>[] | undefined {
  if (!groups) return undefined
  const shown = new Set(rows)
  return groups
    .map((group) => ({ ...group, rows: group.rows.filter((row) => shown.has(row)) }))
    .filter((group) => group.rows.length > 0)
}
