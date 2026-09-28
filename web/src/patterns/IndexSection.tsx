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
