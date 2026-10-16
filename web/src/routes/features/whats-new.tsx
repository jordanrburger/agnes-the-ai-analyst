import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import {
  ChartTile,
  CollapsibleList,
  DateRangeFilter,
  IndexPage,
  Note,
  ViewTabs,
  formatTimestamp,
  type Facet,
  type FacetSelection,
} from '../../patterns'
import { applyFacets } from '../../patterns/facets'
import { searchRows } from '../../patterns/IndexPage'
import { SectionCard } from '../../patterns/SectionCard'
import { agnesFeaturesApi } from '../../features/agnes-features/api'
import { EntryDetail, EntrySummary } from '../../features/agnes-features/parts'
import {
  DEFAULT_RANGE,
  RANGE_PRESETS,
  activePreset,
  groupByTheme,
  inRange,
  presetRange,
  rangeOf,
  uncoveredEdges,
  validateTimelineSearch,
  weeklyCounts,
  type RangePreset,
  type TimelineSearch,
} from '../../features/agnes-features/timeline'
import type { FeatureNews, FeatureNewsEntry } from '../../features/agnes-features/types'

export const Route = createFileRoute('/features/whats-new')({
  validateSearch: validateTimelineSearch,
  component: WhatsNewTimelineRoute,
})

const PATH = '/features/whats-new'
const HIGHLIGHTS = 'Only highlights'
const ADMIN = 'Include'
const NORMAL_PREVIEW = 5
const SEARCH_DEBOUNCE_MS = 250
const RANGE_PICKER_PRESETS = [
  { label: 'Last 7 days', days: 7 },
  { label: 'Last 30 days', days: 30 },
  { label: 'Last 90 days', days: 90 },
  { label: 'All time' },
]

function selectionOf(search: TimelineSearch): FacetSelection {
  return {
    ...(search.theme && { theme: search.theme }),
    ...(search.highlights && { highlights: [HIGHLIGHTS] }),
    ...(search.admin && { admin: [ADMIN] }),
  }
}

function pluralChanges(count: number): string {
  return `${count} ${count === 1 ? 'change' : 'changes'}`
}

function WhatsNewTimelineRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const client = useMemo(() => agnesFeaturesApi(api), [api])
  const news = useQuery<FeatureNews>({
    queryKey: ['agnes-features', 'news'],
    queryFn: () => client.news(),
  })
  const today = useMemo(() => new Date(), [])
  const [term, setTerm] = useState(search.q ?? '')

  useEffect(() => {
    document.title = `What's new — ${bootstrap.instance.brand}`
  }, [bootstrap.instance.brand])

  useEffect(() => {
    setTerm(search.q ?? '')
  }, [search.q])

  useEffect(() => {
    if (term === (search.q ?? '')) return
    const timer = window.setTimeout(() => {
      void navigate({
        resetScroll: false,
        replace: true,
        search: (prev) => ({ ...prev, q: term.trim() === '' ? undefined : term.trim() }),
      })
    }, SEARCH_DEBOUNCE_MS)
    return () => window.clearTimeout(timer)
  }, [term, search.q, navigate])

  const entries = useMemo(() => news.data?.entries ?? [], [news.data])
  const themes = useMemo(() => news.data?.themes ?? [], [news.data])
  const range = rangeOf(search, today)
  const includeAdmin = search.admin === true
  const audienceOk = (entry: FeatureNewsEntry) => includeAdmin || entry.audience === 'everyone'
  const visible = entries.filter((entry) => inRange(entry, range) && audienceOk(entry))
  const adminInRange = entries.filter(
    (entry) => entry.audience === 'admin' && inRange(entry, range),
  ).length

  const facetList: Facet<FeatureNewsEntry>[] = [
    {
      key: 'theme',
      label: 'Theme',
      values: (entry) => [entry.theme],
      order: themes.map((theme) => theme.id),
      display: (id) => themes.find((theme) => theme.id === id)?.title ?? id,
    },
    {
      key: 'highlights',
      label: 'Highlights',
      values: (entry) => (entry.importance === 'major' ? [HIGHLIGHTS] : []),
      options: [HIGHLIGHTS],
    },
    {
      key: 'admin',
      label: 'Admin changes',
      values: () => [ADMIN],
      options: [ADMIN],
      counts: { [ADMIN]: adminInRange },
    },
  ]
  const selection = selectionOf(search)
  const searchField = {
    label: 'Search changes',
    placeholder: 'Search by title or summary',
    value: term,
    onChange: setTerm,
    searchText: (entry: FeatureNewsEntry) => [entry.title, entry.summary],
  }
  const shown = applyFacets(searchRows(visible, searchField), facetList, selection)

  const choosePreset = (preset: RangePreset) =>
    void navigate({
      resetScroll: false,
      search: (prev) => ({
        ...prev,
        range: preset === DEFAULT_RANGE ? undefined : preset,
        from: undefined,
        to: undefined,
      }),
    })
  const resetAll = () =>
    void navigate({
      resetScroll: false,
      search: () => ({}),
    })
  const changeFacets = (next: FacetSelection) => {
    const cleared = Object.values(next).every((values) => values.length === 0)
    if (cleared && Object.keys(selection).length > 0) {
      resetAll()
      return
    }
    void navigate({
      resetScroll: false,
      search: (prev) => ({
        ...prev,
        theme: next.theme?.length ? [...next.theme] : undefined,
        highlights: next.highlights?.length ? (true as const) : undefined,
        admin: next.admin?.length ? (true as const) : undefined,
      }),
    })
  }

  const edition = news.data?.edition
  const edges = edition ? uncoveredEdges(range, edition) : { before: false, after: false }
  const weeks = weeklyCounts(shown)
  const actions = shown.filter((entry) => entry.action)
  const preset = activePreset(search)

  return (
    <IndexPage<FeatureNewsEntry>
      header={{
        eyebrow: 'Agnes features',
        title: "What's new",
        subtitle: 'What changed in Agnes, by feature area. Pick a period to see what you missed.',
      }}
      secondaryAction={{ label: 'Formal changelog', href: '/whats-new' }}
      views={
        <ViewTabs
          views={RANGE_PRESETS.map((item) => ({
            id: item.id,
            label: item.label,
            href: item.id === DEFAULT_RANGE ? PATH : `${PATH}?range=${item.id}`,
            count: news.data
              ? entries.filter(
                  (entry) => inRange(entry, presetRange(item.id, today)) && audienceOk(entry),
                ).length
              : undefined,
          }))}
          activeId={preset}
          onSelect={(id) => choosePreset(id as RangePreset)}
        />
      }
      intro={
        weeks.length > 1 ? (
          <ChartTile
            title="Changes per week"
            description={`${pluralChanges(shown.length)} in the period shown`}
            kind="bar"
            data={weeks}
            xKey="week"
            series={[{ dataKey: 'changes', name: 'Changes' }]}
            height={160}
            empty="No changes in this period."
          />
        ) : undefined
      }
      notice={
        <>
          {edition && (edges.before || edges.after) && (
            <Note tone="neutral">
              This edition covers {formatTimestamp(edition.coverage_start, { dateOnly: true })} to{' '}
              {formatTimestamp(edition.reviewed_through_date, { dateOnly: true })}. Changes outside
              that span are not listed yet.
            </Note>
          )}
          {actions.length > 0 && (
            <Note tone="warn" heading="Action needed">
              <ul>
                {actions.map((entry) => (
                  <li key={entry.id}>
                    <a href={entry.href}>{entry.title}</a>: {entry.action}
                  </li>
                ))}
              </ul>
            </Note>
          )}
        </>
      }
      search={searchField}
      facets={{
        label: 'Filter changes',
        list: facetList,
        selection,
        onChange: changeFacets,
        noun: 'change',
      }}
      display={
        <DateRangeFilter
          value={{ since: range.since, until: range.until }}
          presets={RANGE_PICKER_PRESETS}
          onChange={(next) =>
            void navigate({
              resetScroll: false,
              search: (prev) => ({
                ...prev,
                range: next.since === '' && next.until === '' ? ('all' as const) : undefined,
                from: next.since === '' ? undefined : next.since,
                to: next.until === '' ? undefined : next.until,
              }),
            })
          }
        />
      }
      query={{
        data: visible,
        isPending: news.isPending,
        isError: news.isError,
        error: news.error,
      }}
      body={{
        results: (rows) =>
          groupByTheme(rows, themes).map((group) => (
            <SectionCard
              key={group.theme.id}
              id={`theme-${group.theme.id}`}
              title={group.theme.title}
              meta={pluralChanges(group.major.length + group.normal.length)}
              actions={<a href={`/features/${group.theme.slug}`}>Read about it</a>}
            >
              {group.major.length > 0 && (
                <ul className="tw:mb-4 tw:flex tw:flex-col tw:gap-4">
                  {group.major.map((entry) => (
                    <li key={entry.id} className="tw:flex tw:flex-col tw:gap-2">
                      <strong>
                        <EntrySummary entry={entry} />
                      </strong>
                      <EntryDetail entry={entry} />
                    </li>
                  ))}
                </ul>
              )}
              {group.normal.length > 0 && (
                <CollapsibleList
                  label={`Changes in ${group.theme.title}`}
                  initialCount={NORMAL_PREVIEW}
                  wrap
                  items={group.normal.map((entry) => ({
                    id: entry.id,
                    summary: <EntrySummary entry={entry} />,
                    detail: <EntryDetail entry={entry} />,
                  }))}
                />
              )}
            </SectionCard>
          )),
        emptyAction: <a href={`${PATH}?range=all`}>Show every period</a>,
        messages: {
          loading: 'Loading what is new…',
          empty:
            entries.length === 0
              ? 'No changes are listed yet.'
              : 'Nothing changed in this period in the current edition. Try a longer period.',
          nothingFound: 'No change matches. Widen the period or clear the search and filters.',
          failed: news.error ? `Failed to load: ${news.error.message}` : undefined,
        },
      }}
    />
  )
}
