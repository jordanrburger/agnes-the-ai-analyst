import { Badge } from '@keboola/design'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useEffect, useRef, type ReactNode } from 'react'
import {
  DebouncedSearchInput,
  FacetChips,
  FacetFilter,
  IndexBody,
  Note,
  Pager,
  TitleCell,
  useFacetMenu,
  type Column,
  type Facet,
  type FacetMenu,
  type FacetSelection,
} from '../../patterns'
import {
  MEMORY_SIGNALS,
  PAGE_SIZE,
  UNPLACED,
  UNPLACED_LABEL,
  type FacetRow,
  type MemorySignalKind,
  type SessionAnalysisApi,
  type StartedBy,
  type Summary,
  type TaxonomyLevel,
  type TaxonomyTree,
} from './api'
import {
  failureLabel,
  fmtN,
  memorySignalLabel,
  placementLabel,
  sentimentLabel,
  signalSourceLabel,
  sourceLabel,
  STARTED_BY_LABELS,
} from './format'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { StatusMark } from '../../patterns/StatusMark'
import {
  conversationQuery,
  filterKey,
  hrefFor,
  pageOffset,
  STARTED_BY,
  type FilterKey,
  type Outcome,
  type Quality,
  type SaSearch,
} from './search'

export const QUALITY_LABELS: Record<Quality, string> = {
  any: 'Flagged by audit',
  low_confidence: 'Low confidence',
  contradiction: 'Self-contradicting',
  unplaced: 'Unplaced',
  unlabelled: 'Missing label or summary',
}

const MEMORY_REACHED = 'Reached by a memory item'

const OUTCOME_LABELS: Record<Outcome, string> = {
  succeeded: 'Succeeded',
  failed: 'Failed',
  refused: 'Correct Refusal',
}

function outcomeOf(row: FacetRow): Outcome {
  if (row.task_succeeded) return 'succeeded'
  return row.correct_refusal ? 'refused' : 'failed'
}

function reverse<K extends string>(labels: Record<K, string>, label: string): K | undefined {
  return (Object.keys(labels) as K[]).find((key) => labels[key] === label)
}

function present(values: (string | null | undefined)[]): string[] {
  return values.filter((value): value is string => Boolean(value))
}

export interface ConversationFilters {
  facets: Facet<FacetRow>[]
  selection: FacetSelection
  onChange: (next: FacetSelection) => void
  menu: FacetMenu
}

function nodeNames(tree: TaxonomyTree | undefined, level: TaxonomyLevel): Map<string, string> {
  return new Map(
    (tree?.nodes ?? [])
      .filter((node) => node.level === level && node.name)
      .map((node) => [node.id, node.name!] as const),
  )
}

function hierarchyFacets(tree: TaxonomyTree): Facet<FacetRow>[] {
  const themes = nodeNames(tree, 'theme')
  const topics = nodeNames(tree, 'topic')
  return [
    {
      key: 'theme',
      label: 'Theme',
      single: true,
      values: (row) => present([row.theme_id]),
      options: [...themes.keys()],
      display: (id) => themes.get(id) ?? id,
    },
    {
      key: 'topic',
      label: 'Topic',
      single: true,
      values: (row) => present([row.topic_id]),
      options: [...topics.keys()],
      display: (id) => topics.get(id) ?? id,
    },
  ]
}

export function useConversationFilters(
  search: SaSearch,
  summary: Summary | undefined,
  setSearch: (patch: SaSearch) => void,
  tree?: TaxonomyTree,
): ConversationFilters {
  const menu = useFacetMenu()
  const categoryNames = new Map<string, string>([[UNPLACED, UNPLACED_LABEL]])
  for (const row of summary?.by_category ?? [])
    if (row.category_id && row.category_name) categoryNames.set(row.category_id, row.category_name)
  const categoryLabel = (id: string) => categoryNames.get(id) ?? id
  const taxonomyFacets = tree ? hierarchyFacets(tree) : []
  const facets: Facet<FacetRow>[] = [
    ...taxonomyFacets.slice(0, 1),
    {
      key: 'category',
      label: 'Category',
      single: true,
      values: (row) =>
        !summary?.taxonomy.available || row.placement === 'probe'
          ? []
          : [row.category_id ?? UNPLACED],
      options: summary?.taxonomy.available
        ? (summary.by_category ?? []).map((row) => row.category_id ?? UNPLACED)
        : [],
      display: categoryLabel,
    },
    ...taxonomyFacets.slice(1),
    {
      key: 'outcome',
      label: 'Outcome',
      single: true,
      values: (row) => [OUTCOME_LABELS[outcomeOf(row)]],
      options: Object.values(OUTCOME_LABELS),
    },
    {
      key: 'sentiment',
      label: 'Sentiment',
      single: true,
      values: (row) => present([row.user_sentiment]),
      options: present((summary?.by_sentiment ?? []).map((row) => row.user_sentiment)),
      display: sentimentLabel,
    },
    {
      key: 'failure',
      label: 'Failure type',
      single: true,
      values: (row) => present([row.failure_type]),
      options: present((summary?.by_failure_type ?? []).map((row) => row.failure_type)),
      display: failureLabel,
    },
    {
      key: 'signal',
      label: 'Memory signal',
      single: true,
      values: () => [],
      options: [...MEMORY_SIGNALS],
      display: memorySignalLabel,
    },
    {
      key: 'memory',
      label: 'Memory item',
      single: true,
      values: () => [],
      options: [MEMORY_REACHED],
    },
    {
      key: 'quality',
      label: 'Quality',
      single: true,
      values: (row) =>
        row.flags?.length
          ? [QUALITY_LABELS.any, ...row.flags.map((flag) => QUALITY_LABELS[flag])]
          : [],
      options: Object.values(QUALITY_LABELS),
    },
  ]
  const labels: Record<FilterKey, (value: string) => string> = {
    theme: (value) => value,
    category: (value) => value,
    topic: (value) => value,
    outcome: (value) => OUTCOME_LABELS[value as Outcome],
    sentiment: (value) => value,
    failure: (value) => value,
    signal: (value) => value,
    memory: () => MEMORY_REACHED,
    quality: (value) => QUALITY_LABELS[value as Quality],
  }
  const selection: Record<string, string[]> = {}
  for (const key of Object.keys(labels) as FilterKey[]) {
    const value = search[key]
    if (value) selection[key] = [labels[key](value)]
  }
  const onChange = (next: FacetSelection) => {
    const pick = (key: FilterKey) => {
      const values = next[key] ?? []
      const current = selection[key]?.[0]
      return values.find((value) => value !== current) ?? values[0]
    }
    const category = pick('category')
    const outcome = pick('outcome')
    const quality = pick('quality')
    setSearch({
      theme: pick('theme'),
      category,
      topic: pick('topic'),
      outcome: outcome ? reverse(OUTCOME_LABELS, outcome) : undefined,
      sentiment: pick('sentiment'),
      failure: pick('failure'),
      signal: pick('signal') as MemorySignalKind | undefined,
      memory: pick('memory') ? 'reached' : undefined,
      quality: quality ? reverse(QUALITY_LABELS, quality) : undefined,
      thread: undefined,
      source: undefined,
    })
  }
  return { facets, selection, onChange, menu }
}

export function useAudienceFilters(
  search: SaSearch,
  summary: Summary | undefined,
  setSearch: (patch: SaSearch) => void,
): ConversationFilters {
  const menu = useFacetMenu()
  const people = new Map((summary?.by_person ?? []).map((row) => [row.user_id, row.name] as const))
  const agents = new Map((summary?.by_agent ?? []).map((row) => [row.agent_id, row] as const))
  const facets: Facet<FacetRow>[] = [
    {
      key: 'started',
      label: 'Started by',
      single: true,
      values: (row) => present([row.started_by]),
      options: [...STARTED_BY],
      counts: Object.fromEntries(
        (summary?.by_started_by ?? []).map((row) => [row.started_by, row.total]),
      ),
      display: (value) => STARTED_BY_LABELS[value as StartedBy] ?? value,
    },
    {
      key: 'person',
      label: 'Person',
      single: true,
      values: (row) => present([row.user_id]),
      options: [...people.keys()],
      display: (id) => people.get(id) ?? id,
    },
    {
      key: 'agent',
      label: 'Agent',
      single: true,
      values: (row) => present([row.agent_id]),
      options: [...agents.keys()],
      counts: Object.fromEntries([...agents].map(([id, row]) => [id, row.total])),
      display: (id) => agents.get(id)?.name ?? id,
    },
  ]
  const selection: Record<string, string[]> = {}
  if (search.started) selection.started = [search.started]
  if (search.person) selection.person = [search.person]
  if (search.agent) selection.agent = [search.agent]
  const onChange = (next: FacetSelection) => {
    const pick = (key: string) => {
      const values = next[key] ?? []
      const current = selection[key]?.[0]
      return values.find((value) => value !== current) ?? values[0]
    }
    setSearch({
      started: pick('started') as StartedBy | undefined,
      person: pick('person'),
      agent: pick('agent'),
      thread: undefined,
      source: undefined,
    })
  }
  return { facets, selection, onChange, menu }
}

export function AudienceFilter({ filters }: { filters: ConversationFilters }) {
  return (
    <FacetFilter
      label="Filter the whole page by who started the conversation"
      facets={filters.facets}
      rows={[]}
      selection={filters.selection}
      onChange={filters.onChange}
      menu={filters.menu}
      counts={false}
    />
  )
}

export function AudienceChips({ filters }: { filters: ConversationFilters }) {
  return (
    <FacetChips
      facets={filters.facets}
      selection={filters.selection}
      onChange={filters.onChange}
      onEdit={(key) => filters.menu.openAt(key)}
    />
  )
}

export function FilterControl({
  filters,
  rows,
}: {
  filters: ConversationFilters
  rows: FacetRow[]
}) {
  return (
    <FacetFilter
      label="Filter conversations"
      facets={filters.facets}
      rows={rows}
      selection={filters.selection}
      onChange={filters.onChange}
      menu={filters.menu}
      counts={false}
    />
  )
}

function Chip({ children, warn }: { children: ReactNode; warn?: boolean }) {
  return (
    <Badge variant="pill" color={warn ? 'orange-inverse' : 'gray-inverse'}>
      {children}
    </Badge>
  )
}

export function OutcomeChip({ succeeded }: { succeeded: boolean | null | undefined }) {
  if (succeeded == null) return <>—</>
  return succeeded ? <StatusMark tone="found" label="Succeeded" /> : <StatusMark tone="failed" />
}

function signalChips(row: FacetRow): ReactNode[] {
  const chips: ReactNode[] = [<OutcomeChip key="outcome" succeeded={row.task_succeeded} />]
  if (row.correct_refusal) chips.push(<Chip key="refusal">Correct Refusal</Chip>)
  if (row.is_technical_failure)
    chips.push(
      <Chip key="technical" warn>
        Technical
      </Chip>,
    )
  chips.push(<Chip key="completed">{row.conversation_completed ? 'Completed' : 'Partial'}</Chip>)
  if (row.user_sentiment) {
    const bad = row.user_sentiment === 'frustrated' || row.user_sentiment === 'negative'
    chips.push(
      <Chip key="sentiment" warn={bad}>
        {sentimentLabel(row.user_sentiment)}
      </Chip>,
    )
  }
  if (row.estimated_satisfaction != null)
    chips.push(<Chip key="sat">{`Satisfaction ${row.estimated_satisfaction}/5`}</Chip>)
  if (row.tool_error_count)
    chips.push(
      <Chip key="errors" warn>
        {pluralize(row.tool_error_count, 'tool error', 'tool errors')}
      </Chip>,
    )
  if (row.contains_code) chips.push(<Chip key="code">Code</Chip>)
  if (row.success_signal_source)
    chips.push(<Chip key="signal">{signalSourceLabel(row.success_signal_source)}</Chip>)
  return chips
}

export function rowKey(row: { source: string; thread_id: string }): string {
  return `${row.source}/${row.thread_id}`
}

function conversationColumns(search: SaSearch): Column<FacetRow>[] {
  return [
    {
      id: 'conversation',
      header: 'Conversation',
      cell: (row) => (
        <TitleCell
          href={hrefFor({
            ...search,
            view: 'conversations',
            thread: row.thread_id,
            source: row.source as 'chat' | 'analyst',
          })}
          title={row.task_label || '(no label)'}
          description={row.task_summary || 'No summary produced.'}
        />
      ),
    },
    {
      id: 'signals',
      header: 'Signals',
      cell: (row) => <span className="tw:flex tw:flex-wrap tw:gap-1">{signalChips(row)}</span>,
    },
    { id: 'category', header: 'Category', cell: placementLabel },
    { id: 'turns', header: 'Turns', cell: (row) => fmtN(row.turn_count) },
    { id: 'source', header: 'Source', cell: (row) => sourceLabel(row.source) },
  ]
}

export function useConversations(
  client: SessionAnalysisApi,
  search: SaSearch,
  hierarchy: boolean,
  enabled = true,
) {
  const key = JSON.stringify([filterKey(search), hierarchy])
  const offset = search.thread ? 0 : pageOffset(search, PAGE_SIZE)
  const query = useQuery({
    queryKey: ['admin-session-analysis', 'facets', key, offset],
    queryFn: () => client.facets(conversationQuery(search, offset, PAGE_SIZE, hierarchy)),
    placeholderData: keepPreviousData,
    enabled,
  })
  return { query, page: search.page ?? 1, hierarchy }
}

export function ConversationSearch({
  search,
  setSearch,
}: {
  search: SaSearch
  setSearch: (patch: SaSearch) => void
}) {
  return (
    <DebouncedSearchInput
      q={search.q}
      label="Search conversations"
      placeholder="Search labels and summaries"
      onCommit={(next) => setSearch({ q: next || undefined, thread: undefined, source: undefined })}
    />
  )
}

export function conversationsMeta(search: SaSearch, total: number | undefined): string | undefined {
  if (search.thread) return undefined
  if (total === undefined) return undefined
  return total
    ? `${pluralize(total, 'conversation', 'conversations')} ${pluralWord(total, 'matches', 'match')}`
    : undefined
}

export function ConversationsBody({
  search,
  setSearch,
  filters,
  conversations,
  openKey,
  onOpen,
}: {
  search: SaSearch
  setSearch: (patch: SaSearch) => void
  filters: ConversationFilters
  conversations: ReturnType<typeof useConversations>
  openKey: string | null
  onOpen: (row: FacetRow) => void
}) {
  const { query, page, hierarchy } = conversations
  const rows = query.data?.rows
  const opened = useRef<string | null>(null)
  const settled = !query.isPlaceholderData
  useEffect(() => {
    const first = rows?.[0]
    if (!settled || !search.thread || !first) return
    if (first.thread_id !== search.thread) return
    if (search.source && first.source !== search.source) return
    const key = `${search.source ?? ''}/${search.thread}`
    if (opened.current === key) return
    opened.current = key
    onOpen(first)
  }, [rows, settled, search.thread, search.source, onOpen])
  const narrowed =
    Object.keys(filters.selection).length > 0 ||
    Boolean(hierarchy && search.q) ||
    Boolean(search.started || search.person || search.agent)
  return (
    <>
      {search.thread && (
        <Note
          tone="neutral"
          action={{
            label: 'Show the whole window',
            onClick: () => setSearch({ thread: undefined, source: undefined }),
          }}
        >
          One conversation, opened from a link.
        </Note>
      )}
      <FacetChips
        facets={filters.facets}
        selection={filters.selection}
        onChange={filters.onChange}
        onEdit={(key) => filters.menu.openAt(key)}
      />
      <IndexBody<FacetRow>
        columns={conversationColumns(search)}
        rows={rows}
        rowKey={rowKey}
        selectedKey={openKey}
        state={
          query.isPending
            ? 'loading'
            : query.isError
              ? 'failed'
              : rows!.length > 0
                ? 'ready'
                : narrowed
                  ? 'nothing_found'
                  : 'empty'
        }
        tableClassName="ds-table"
        onRowActivate={onOpen}
        onClear={() =>
          setSearch({
            q: undefined,
            theme: undefined,
            category: undefined,
            topic: undefined,
            outcome: undefined,
            sentiment: undefined,
            failure: undefined,
            signal: undefined,
            memory: undefined,
            quality: undefined,
            started: undefined,
            person: undefined,
            agent: undefined,
          })
        }
        messages={{
          loading: 'Loading conversations…',
          empty: 'No conversations analyzed in this window.',
          nothingFound: search.q
            ? 'No conversations match this search.'
            : 'No conversations match these filters.',
          failed: 'Failed to load conversations.',
        }}
        footer={
          query.data && !search.thread && query.data.total > PAGE_SIZE ? (
            <Pager
              label="Conversation pages"
              page={page}
              range={{ total: query.data.total, pageSize: PAGE_SIZE, noun: 'conversations' }}
            />
          ) : null
        }
      />
    </>
  )
}
