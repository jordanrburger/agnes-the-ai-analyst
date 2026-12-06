import { SectionTitle } from './RecordTitle'
import { SearchInput, Skeleton } from '@keboola/design'
import type { ReactNode } from 'react'
import { DebouncedSearchInput } from './DebouncedSearchInput'
import { useFacetMenu } from './FacetFilter'
import { FacetChipRow, FacetMenuControl, type ListFacets } from './facetBar'
import { applyFacets, appliedCount, countText } from './facets'
import { useState } from 'react'
import { GroupHeadTable, type GroupHeadProps } from './groupToggle'
import {
  IndexBody,
  IndexResults,
  stateAction,
  type IndexBodyProps,
  type IndexGroup,
  type IndexResultsProps,
} from './IndexBody'
import { searchRows, type IndexSearch, type QueryLike } from './IndexPage'
import { useSharedSection } from './sharedToolbar'
import { StateView, type ViewState } from './StateView'

export interface IndexSectionProps<T> {
  sectionId?: string
  /** Extra class on the section, for page CSS keyed on the legacy wrapper
      (e.g. `adp-section`). */
  className?: string
  title: ReactNode
  headless?: boolean
  /** Trailing head readout, e.g. "3 packages" (`.apg-sechead__count`). */
  meta?: ReactNode
  /** Links or buttons in the section head (`.apg-sechead__end`). */
  actions?: ReactNode
  query: QueryLike<T[]>
  search?: IndexSearch<T>
  filter?: { control: ReactNode; active: boolean; clear?: () => void }
  facets?: ListFacets<T>
  /** Filtered-count readout at the toolbar's end; `countText` from facets.ts. */
  count?: { noun: string; plural?: string } | { text: ReactNode }
  /** Toolbar group aria-label, e.g. "Search and filter data packages". */
  toolbarLabel?: string
  /** Replaces the whole toolbar + body when the query returned no rows. */
  empty?: ReactNode
  nothingFound?: string
  nothingFoundActions?: ReactNode
  /** Controls beside Filter in the toolbar (a Display menu). */
  toolbarExtra?: ReactNode
  folded?: boolean
  onFoldedChange?: (folded: boolean) => void
  anchorId?: string
  /** `groups` may be a function of the rows left after search and filters. */
  body: IndexSectionBody<T> | (Omit<IndexResultsProps<T>, 'onClear'> & { groups?: never })
}

type IndexSectionBody<T> = Omit<IndexBodyProps<T>, 'rows' | 'state' | 'groups'> & {
  groups?: IndexGroup<T>[] | ((rows: T[]) => IndexGroup<T>[] | undefined)
}

function sectionState<T>(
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

/** One titled list inside an IndexPage: an `.apg-sechead` head, an `.fbar`
    toolbar (search, facets, count), the chip row, and an IndexBody. A page
    with several lists passes several of these to `IndexPage`'s `sections`.
    The head always renders; an empty query swaps the toolbar and table for
    `empty`, as the legacy `{% if … %}…{% else %}<div class="empty-state">`. */
export function IndexSection<T>({
  sectionId,
  className,
  title,
  headless = false,
  meta,
  actions,
  query,
  search,
  filter,
  facets,
  count,
  toolbarLabel,
  empty,
  nothingFound,
  nothingFoundActions,
  toolbarExtra,
  folded: foldedProp,
  onFoldedChange,
  anchorId,
  body,
}: IndexSectionProps<T>) {
  const menu = useFacetMenu()
  const [foldedState, setFoldedState] = useState(false)
  const folded = foldedProp ?? foldedState
  const setFolded = (next: boolean) => {
    if (foldedProp === undefined) setFoldedState(next)
    onFoldedChange?.(next)
  }
  const shared = useSharedSection<T>(sectionId)
  const all = query.data ?? []
  const term = search?.value.trim() ?? ''
  const searched = searchRows(all, search)
  const rows = shared
    ? shared.filter(all)
    : facets
      ? applyFacets(searched, facets.list, facets.selection)
      : searched
  const narrowed = shared
    ? shared.narrowed
    : term !== '' ||
      filter?.active === true ||
      (facets ? appliedCount(facets.selection) > 0 : false)
  const fetchedFor = search?.server === true ? (search.fetchedFor ?? '') : ''
  const narrowedOnServer =
    !shared &&
    (filter?.active === true || (search?.server === true && (term !== '' || fetchedFor !== '')))
  const state = sectionState(query, rows, narrowed, narrowedOnServer)
  const showEmpty = state === 'empty' && empty !== undefined
  const loading = state === 'loading'
  const showToolbar =
    !shared &&
    !(search?.joint === true && !facets && !filter && !toolbarExtra && !count) &&
    (loading ||
      state === 'ready' ||
      state === 'nothing_found' ||
      (state === 'failed' && narrowedOnServer))
  const belowTable = state === 'nothing_found' && nothingFound !== undefined
  const clearable =
    !shared &&
    !(filter?.active === true && filter.clear === undefined) &&
    (term !== '' ||
      (facets ? appliedCount(facets.selection) > 0 : false) ||
      filter?.active === true)
  const onClear = clearable
    ? () => {
        if (search && term !== '') search.onChange('')
        if (facets && appliedCount(facets.selection) > 0) facets.onChange({})
        if (filter?.active) filter.clear?.()
      }
    : undefined

  const headMeta = shared ? countText(rows.length, all.length, shared.section.noun) : meta
  const groupHead: GroupHeadProps | undefined = shared
    ? {
        label: title,
        count: rows.length,
        countLabel: loading ? '' : headMeta,
        open: !folded,
        onToggle: () => setFolded(!folded),
        end: actions,
        section: true,
      }
    : undefined
  const footerNode = belowTable ? (
    <StateView
      state="nothing_found"
      message={nothingFound}
      action={
        onClear || nothingFoundActions ? (
          <>
            {stateAction('nothing_found', undefined, onClear)}
            {nothingFoundActions}
          </>
        ) : undefined
      }
    />
  ) : (
    body.footer
  )
  return (
    <section
      id={anchorId}
      className={['index-section', shared && 'index-section--grouped', className]
        .filter(Boolean)
        .join(' ')}
      aria-label={headless && typeof title === 'string' ? title : undefined}
    >
      {shared || headless ? null : (
        <div className="apg-sechead">
          <SectionTitle className="apg-sechead__title">{title}</SectionTitle>
          {meta && !loading && <span className="apg-sechead__count">{meta}</span>}
          {actions && <span className="apg-sechead__end">{actions}</span>}
        </div>
      )}
      {groupHead && (folded || showEmpty) && <GroupHeadTable {...groupHead} />}
      {shared && folded ? null : showEmpty ? (
        empty
      ) : (
        <>
          {showToolbar && (
            <>
              <div className="fbar" role="group" aria-label={toolbarLabel}>
                {search && (
                  <div className="fbar__search" role="search">
                    {search.server && search.debounce ? (
                      <DebouncedSearchInput
                        q={search.value}
                        label={search.label}
                        placeholder={search.placeholder ?? ''}
                        maxLength={search.debounce.maxLength}
                        onCommit={search.onChange}
                      />
                    ) : (
                      <SearchInput
                        type="search"
                        className="fbar__search-input"
                        placeholder={search.placeholder}
                        aria-label={search.label}
                        autoComplete="off"
                        value={search.value}
                        disableDebounce
                        allowClear
                        onValueChange={search.onChange}
                      />
                    )}
                  </div>
                )}
                {filter?.control}
                {facets && <FacetMenuControl facets={facets} rows={all} menu={menu} />}
                {toolbarExtra}
                {count && (
                  <span className="fbar__end">
                    {loading ? (
                      <span className="fbar__count fbar__count--pending" aria-hidden="true">
                        <Skeleton height="xxs" />
                      </span>
                    ) : (
                      <span className="fbar__count" role="status" aria-live="polite">
                        {'text' in count
                          ? count.text
                          : countText(rows.length, all.length, count.noun, count.plural)}
                      </span>
                    )}
                  </span>
                )}
              </div>
              {facets && <FacetChipRow facets={facets} menu={menu} />}
            </>
          )}
          {body.results ? (
            <>
              {groupHead && <GroupHeadTable {...groupHead} />}
              {belowTable ? (
                footerNode
              ) : (
                <IndexResults
                  {...body}
                  rows={rows}
                  state={state}
                  onClear={onClear}
                  onRetry={query.refetch ? () => void query.refetch?.() : undefined}
                />
              )}
            </>
          ) : (
            <IndexBody
              {...body}
              groupHead={groupHead}
              groups={typeof body.groups === 'function' ? body.groups(rows) : body.groups}
              rows={rows}
              state={belowTable ? 'ready' : state}
              onClear={onClear}
              onRetry={query.refetch ? () => void query.refetch?.() : undefined}
              footer={footerNode}
            />
          )}
        </>
      )}
    </section>
  )
}
