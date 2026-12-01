import { knowledgeNav } from '../../features/knowledge/KnowledgeNav'
import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { KEYS, libraryApi } from '../../features/library/api'
import { entriesOf } from '../../features/library/types'
import {
  IndexPage,
  ResourceName,
  foldText,
  type Column,
  type Facet,
  type FacetSelection,
} from '../../patterns'
import {
  HIDE_BELOW,
  StackedStatus,
  kindColumn,
  WIDTH,
  statusColumn,
  textColumn,
} from '../../features/knowledge/columns'
import { KIND_SINGULAR } from '../../features/knowledge/definitionGroups'
import { kindInfo } from '../../features/knowledge/definitions'
import { useMemoryActions } from '../../features/knowledge/memoryActions'
import { useCuratorReview } from '../../features/knowledge/curatorReview'
import { useReportOrAsk } from '../../features/knowledge/ReportOrAsk'
import { knowledgeHeader } from '../../features/knowledge/tabs'
import { TopicItemPanel, topicItemKey } from '../../features/knowledge/TopicItemPanel'
import type { Topic } from '../../features/knowledge/topics'
import { useTopics } from '../../features/knowledge/useTopics'
import { layerOf, reachesWord } from '../../features/knowledge/memoryGroups'
import { learnedChecksOn } from '../../features/knowledge/learnedChecks'
import { useValidatedSearch } from '../../useValidatedSearch'

interface AllSearch {
  q?: string
  sel?: string
}

export const Route = createFileRoute('/knowledge/all')({
  validateSearch: (raw: Record<string, unknown>): AllSearch => ({
    ...(typeof raw.q === 'string' && raw.q !== '' ? { q: raw.q } : {}),
    ...(typeof raw.sel === 'string' && raw.sel !== '' ? { sel: raw.sel } : {}),
  }),
  component: AllRoute,
})

interface AllRow {
  sel: string
  href?: string
  kind: 'Semantic layer' | 'Decision' | 'Company memory' | 'Data' | 'Document'
  kindLabel: string
  glyph: { kind: string; tone: string }
  title: string
  summary: string
  area: string | null
  applies: string | null
  mark: { tone: never; label: string } | null
  topic: Topic | undefined
  needsYou: boolean
}

const KIND_ORDER = ['Semantic layer', 'Decision', 'Company memory', 'Data', 'Document'] as const

const DATA_SECTIONS = new Set(['data_package', 'recipe'])

function useRows() {
  const { api, bootstrap } = Route.useRouteContext()
  const data = useTopics(api, bootstrap, true)
  const library = useQuery({
    queryKey: KEYS.page(),
    queryFn: () => libraryApi(api).page(),
    staleTime: 5 * 60_000,
  })
  const rows = useMemo<AllRow[]>(() => {
    const topicOf = new Map<string, Topic>()
    for (const t of data.topics) {
      for (const d of [...t.definitions, ...t.answers])
        topicOf.set(topicItemKey.definition(d.key), t)
      for (const d of t.decisions) topicOf.set(topicItemKey.decision(d.decision!.id), t)
      for (const m of t.memory) topicOf.set(topicItemKey.memory(m.item.id), t)
    }
    const out: AllRow[] = []
    for (const d of data.definitionRows) {
      const sel = topicItemKey.definition(d.key)
      const info = kindInfo(d.kind)
      out.push({
        sel,
        kind: 'Semantic layer',
        kindLabel: KIND_SINGULAR[d.kind],
        glyph: { kind: info.glyph, tone: info.tone },
        title: d.name,
        summary: d.glossary?.text || d.summary,
        area: topicOf.get(sel)?.area ?? null,
        applies: 'Company',
        mark: d.status as AllRow['mark'],
        topic: topicOf.get(sel),
        needsYou: false,
      })
    }
    for (const d of data.decisionRows) {
      const sel = topicItemKey.decision(d.decision!.id)
      out.push({
        sel,
        kind: 'Decision',
        kindLabel: 'Decision',
        glyph: { kind: 'flag', tone: 'collection' },
        title: d.title,
        summary: d.summary,
        area: d.area ?? 'Organization-wide',
        applies: 'Company',
        mark: d.mark as AllRow['mark'],
        topic: topicOf.get(sel),
        needsYou: d.needsAction,
      })
    }
    for (const m of data.memoryRows) {
      if (m.item.state === 'retired' || m.item.dismissed) continue
      const sel = topicItemKey.memory(m.item.id)
      out.push({
        sel,
        kind: 'Company memory',
        kindLabel: 'Company memory',
        glyph: { kind: 'memory', tone: 'memory' },
        title: m.title,
        summary: m.statement,
        area: m.area,
        applies: layerOf(m.item),
        mark: m.mark as AllRow['mark'],
        topic: topicOf.get(sel),
        needsYou: m.needsAction,
      })
    }
    for (const section of library.data?.sections ?? []) {
      const isData = DATA_SECTIONS.has(section.key)
      if (!isData && section.key !== 'files') continue
      for (const entry of entriesOf(section)) {
        if (entry.parentKey) continue
        out.push({
          sel: `library:${entry.key}`,
          href: `/library?${new URLSearchParams({ view: isData ? 'data' : 'files', sel: entry.key }).toString()}`,
          kind: isData ? 'Data' : 'Document',
          kindLabel: isData ? 'Data' : 'Document',
          glyph: { kind: 'library', tone: 'library' },
          title: entry.name,
          summary: entry.description,
          area: null,
          applies: null,
          mark: null,
          topic: undefined,
          needsYou: false,
        })
      }
    }
    return out.sort(
      (a, b) =>
        Number(b.needsYou) - Number(a.needsYou) ||
        a.title.localeCompare(b.title, undefined, { sensitivity: 'base' }),
    )
  }, [data.topics, data.definitionRows, data.decisionRows, data.memoryRows, library.data])
  return { rows, data, api, bootstrap }
}

const columnsFor = (selHref: (sel: string) => string, checks: boolean): Column<AllRow>[] => [
  {
    id: 'name',
    header: 'Name',
    className: 'tw:w-full',
    cell: (row) => (
      <ResourceName
        kind={row.glyph.kind as never}
        tone={row.glyph.tone as never}
        title={row.title}
        href={row.href ?? selHref(row.sel)}
        meta={row.summary ? <span title={row.summary}>{row.summary}</span> : undefined}
        detail={<StackedStatus mark={row.mark} kind={row.kindLabel} />}
      />
    ),
  },
  kindColumn((row: AllRow) => row.kindLabel, HIDE_BELOW.kind),
  textColumn(
    'topic',
    'Topic',
    (row: AllRow) => row.topic?.name ?? null,
    WIDTH.person,
    HIDE_BELOW.person,
  ),
  textColumn(
    'applies',
    reachesWord(checks),
    (row: AllRow) => row.applies,
    WIDTH.kind,
    HIDE_BELOW.updated,
  ),
  statusColumn((row: AllRow) => row.mark, null),
]

const facetsFor = (checks: boolean): Facet<AllRow>[] => [
  { key: 'kind', label: 'Kind', values: (row) => [row.kind], order: [...KIND_ORDER] },
  {
    key: 'area',
    label: 'Domain',
    values: (row) => (row.href ? [] : [row.area ?? 'No domain yet']),
  },
  {
    key: 'applies',
    label: reachesWord(checks),
    values: (row) => (row.applies ? [row.applies] : []),
    order: ['Company'],
  },
  {
    key: 'status',
    label: 'Status',
    values: (row) => (row.href ? [] : [row.mark?.label ?? 'Not reviewed']),
  },
]

function AllRoute() {
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const { rows, data, api, bootstrap } = useRows()
  const [selection, setSelection] = useState<FacetSelection>({})
  const report = useReportOrAsk(api)
  const memoryActions = useMemoryActions(api)
  const review = useCuratorReview(api, data.role !== null && data.role !== 'member', bootstrap)
  const checks = learnedChecksOn(bootstrap)
  const panelSet = useMemo(
    () => ({
      definitions: data.definitionRows.filter((d) => d.kind !== 'query'),
      answers: data.definitionRows.filter((d) => d.kind === 'query'),
      decisions: data.decisionRows,
      memory: data.memoryRows,
    }),
    [data.definitionRows, data.decisionRows, data.memoryRows],
  )
  const selHref = (sel: string) =>
    `/knowledge/all?${new URLSearchParams({ ...(search.q ? { q: search.q } : {}), sel }).toString()}`
  const select = (sel: string | undefined) =>
    void navigate({
      search: (previous) => ({ ...previous, sel }),
      replace: sel === undefined,
      resetScroll: false,
    })
  return (
    <IndexPage
      header={knowledgeHeader('all')}
      nav={knowledgeNav(api, bootstrap)}
      chrome="full"
      search={{
        label: 'Search everything',
        placeholder: 'Search everything',
        value: search.q ?? '',
        onChange: (q) =>
          void navigate({
            search: (previous) => ({ ...previous, q: q.trim() === '' ? undefined : q }),
            replace: true,
            resetScroll: false,
          }),
        searchText: (row: AllRow) =>
          [row.title, row.summary, row.kindLabel, row.area ?? '', row.topic?.name ?? ''].map(
            foldText,
          ),
      }}
      facets={{
        label: 'Filter everything',
        list: facetsFor(checks),
        selection,
        noun: 'item',
        onChange: setSelection,
      }}
      aside={{ open: false, label: 'Item', onClose: () => undefined, title: '', content: null }}
      query={{
        data: data.pending ? undefined : rows,
        isPending: data.pending,
        isError: data.failed,
        error: null,
      }}
      body={{
        columns: columnsFor(selHref, checks),
        rowKey: (row: AllRow) => row.sel,
        onRowActivate: (row: AllRow) =>
          row.href ? void navigate({ href: row.href }) : select(row.sel),
        selectedKey: search.sel ?? null,
        sharedCells: true,
        messages: {
          loading: 'Loading everything',
          empty: {
            title: 'Nothing here yet',
            message:
              'Semantic layer, decisions, company memory, data and documents show up here as your company adds them.',
          },
          failed: 'Brain could not load. Reload the page to try again.',
        },
      }}
    >
      <TopicItemPanel
        topic={panelSet}
        sel={search.sel}
        onSelect={select}
        api={api}
        bootstrap={bootstrap}
        memoryActions={memoryActions}
        role={data.role}
        usedFor={data.usedFor}
        report={report.open}
        review={review}
      />
      {review.dialogs}
      {report.dialog}
      {memoryActions.dialog}
    </IndexPage>
  )
}
