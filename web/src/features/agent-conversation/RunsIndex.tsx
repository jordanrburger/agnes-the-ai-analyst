import { Button, ButtonInline, SearchInput } from '@keboola/design'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  ActivityList,
  FacetChips,
  FacetFilter,
  LoadFailed,
  StateView,
  type Facet,
  type FailedQuery,
  useFacetMenu,
  type FacetSelection,
} from '../../patterns'
import { applyFacets } from '../../patterns/facets'
import {
  matchesTerm,
  runFoldKey,
  runHeadline,
  runMoment,
  runTone,
  SCHEDULE_FACET,
  type IndexRun,
} from './runIndex'
import { useUrlSearchTerm } from '../../patterns/listState'

const runId = (run: IndexRun) => run.id
const RECENT = 5
const SEARCHABLE = 10

export function RunsIndex({
  runs,
  facets,
  selection,
  onSelection,
  scheduleNameOf,
  selectedId,
  selectedPanel,
  onSelect,
  hasMore,
  fetchingMore,
  onMore,
  state,
  failed,
  failedMore,
}: {
  runs: IndexRun[]
  facets: Facet<IndexRun>[]
  selection: FacetSelection
  onSelection: (next: FacetSelection) => void
  scheduleNameOf: (run: IndexRun) => string | undefined
  selectedId: string | null
  selectedPanel?: ReactNode
  onSelect: (run: IndexRun) => void
  hasMore: boolean
  fetchingMore: boolean
  onMore: () => void
  state: 'loading' | 'ready'
  failed?: FailedQuery
  failedMore?: FailedQuery
}) {
  const { term, setTerm } = useUrlSearchTerm('runs_q')
  const [all, setAll] = useState(term.trim() !== '')
  const selectedAt = selectedId ? runs.findIndex((r) => r.id === selectedId) : -1
  useEffect(() => {
    if (selectedAt >= RECENT) setAll(true)
  }, [selectedAt])
  const menu = useFacetMenu()
  const sentinel = useRef<HTMLDivElement>(null)

  const shown = useMemo(
    () => applyFacets(runs, facets, selection).filter((r) => matchesTerm(r, term)),
    [runs, facets, selection, term],
  )
  const filtered = Object.values(selection).some((values) => values.length > 0)
  const scheduleFiltered = (selection[SCHEDULE_FACET]?.length ?? 0) > 0

  useEffect(() => {
    const el = sentinel.current
    if (!el || !all || !hasMore || fetchingMore || typeof IntersectionObserver === 'undefined')
      return
    const io = new IntersectionObserver((hits) => {
      if (hits.some((h) => h.isIntersecting)) onMore()
    })
    io.observe(el)
    return () => io.disconnect()
  }, [all, hasMore, fetchingMore, onMore, runs.length])

  if (state === 'loading') return <StateView state="loading" message="Loading runs…" />
  if (failed) return <LoadFailed what="the runs" query={failed} />
  if (runs.length === 0) return <StateView state="empty" message="No runs yet." />

  const feed = (items: IndexRun[], recent: boolean) => (
    <ActivityList
      search={{ elsewhere: 'Show all runs opens the full list with its own Search runs field.' }}
      layout="feed"
      label={recent ? 'Recent runs' : 'Runs'}
      items={items}
      id={runId}
      moment={runMoment}
      status={runTone}
      title={runHeadline}
      tag={scheduleFiltered ? undefined : scheduleNameOf}
      foldKey={runFoldKey}
      selectedId={selectedId}
      selectedPanel={selectedPanel}
      onActivate={onSelect}
      clamp={1}
      grouped
      limit={recent ? RECENT : undefined}
    />
  )

  if (!all)
    return (
      <div className="run-index">
        {feed(runs, true)}
        {runs.length > RECENT || hasMore ? (
          <div className="run-index__more">
            <ButtonInline color="link" onClick={() => setAll(true)}>
              Show all runs
            </ButtonInline>
          </div>
        ) : null}
      </div>
    )

  const searchable = runs.length > SEARCHABLE || hasMore || filtered || term.trim() !== ''
  return (
    <div className="run-index">
      {searchable ? (
        <div className="run-index__controls">
          <SearchInput
            type="search"
            className="run-index__search"
            placeholder="Search runs"
            aria-label="Search runs"
            autoComplete="off"
            value={term}
            disableDebounce
            allowClear
            onValueChange={setTerm}
          />
          <FacetFilter
            label="Filter runs"
            facets={facets}
            rows={runs}
            selection={selection}
            onChange={onSelection}
            menu={menu}
            counts
            trigger="icon"
          />
        </div>
      ) : null}
      {filtered ? (
        <FacetChips
          facets={facets}
          selection={selection}
          onChange={onSelection}
          onEdit={(key) => menu.openAt(key)}
        />
      ) : null}
      {term.trim() && hasMore ? (
        <p className="run-index__note">Searching the last {runs.length} runs</p>
      ) : null}
      {shown.length === 0 ? (
        <StateView state="nothing_found" message="No runs match." />
      ) : (
        feed(shown, false)
      )}
      {failedMore ? (
        <LoadFailed what="older runs" query={failedMore} />
      ) : hasMore ? (
        <div ref={sentinel}>
          <Button variant="invisible" size="small" onClick={onMore} disabled={fetchingMore}>
            {fetchingMore ? 'Getting older runs…' : 'Show older runs'}
          </Button>
        </div>
      ) : null}
    </div>
  )
}
