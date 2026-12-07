import { Button, FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState, type ReactNode } from 'react'
import { humanError, placeErrors } from '../../api/errorMessages'
import { ApiError, errorDetail } from '../../api/errors'
import {
  ActivityList,
  AppLink,
  ChoiceList,
  ConfirmAction,
  DateRangeFilter,
  DialogShell,
  FactList,
  IndexBody,
  ListSearch,
  Note,
  OverflowMenu,
  QUICK_FILTER_THRESHOLD,
  ResourceName,
  SidePanel,
  SidePanelSection,
  LoadFailed,
  StateView,
  TitleCell,
  Timestamp,
  dayAfter,
  matchesAllTerms,
  relativeAgo,
  type ActivityRowItem,
  type Column,
  type DateRangeValue,
  type Fact,
  type IndexGroup,
  type OverflowMenuItem,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import type {
  MemorySignalKind,
  SessionAnalysisApi,
  TaxonomyConversation,
  TaxonomyEvent,
  TaxonomyLevel,
  TaxonomyNode,
  TaxonomyTree,
  TopicsOverview,
} from './api'
import { EVENTS_LIMIT, type TrendRange } from './api'
import { trendHeader } from './history'
import { OutcomeChip } from './conversations'
import { MIN_RATE_COUNT, fmtN, humanize, pct, rateText } from './format'
import { SuccessCell } from './overview'
import { hrefFor, type SaSearch } from './search'
import { fitModeLabel, runFacts } from './topics'
import { pluralize } from '../../patterns/pluralize'
import { formatNumber } from '../../patterns/numberFormat'
import { sentenceWord } from '../../patterns/statusWords'

const TAXONOMY_KEY = ['admin-session-analysis', 'taxonomy'] as const

export const LEVEL_WORD: Record<TaxonomyLevel, string> = {
  theme: 'Theme',
  category: 'Category',
  topic: 'Topic',
}

const LEVEL_PLURAL: Record<TaxonomyLevel, string> = {
  theme: 'themes',
  category: 'categories',
  topic: 'topics',
}

const CHILD_LEVEL: Partial<Record<TaxonomyLevel, TaxonomyLevel>> = {
  theme: 'category',
  category: 'topic',
}

const PARENT_LEVEL: Partial<Record<TaxonomyLevel, TaxonomyLevel>> = {
  category: 'theme',
  topic: 'category',
}

const NO_PARENT_GROUP = '__no_parent__'

export function nodeName(node: TaxonomyNode): string {
  return node.name ?? `Unnamed ${LEVEL_WORD[node.level].toLowerCase()}`
}

export function useTaxonomy(
  client: SessionAnalysisApi,
  days: number,
  trendRange: TrendRange,
  enabled: boolean,
) {
  return useQuery({
    queryKey: [...TAXONOMY_KEY, days, trendRange],
    queryFn: () => client.taxonomy(days, trendRange),
    placeholderData: keepPreviousData,
    enabled,
  })
}

export interface TaxonomyIndex {
  tree: TaxonomyTree
  byId: Map<string, TaxonomyNode>
  children: (parentId: string) => TaxonomyNode[]
  themes: TaxonomyNode[]
  orphanCategories: TaxonomyNode[]
  orphanTopics: TaxonomyNode[]
  level: (level: TaxonomyLevel) => TaxonomyNode[]
}

function windowCount(node: TaxonomyNode): number {
  return node.health?.conversations ?? 0
}

function byWeight(a: TaxonomyNode, b: TaxonomyNode): number {
  return (
    windowCount(b) - windowCount(a) ||
    b.conversations - a.conversations ||
    nodeName(a).localeCompare(nodeName(b))
  )
}

export function indexTree(tree: TaxonomyTree): TaxonomyIndex {
  const byId = new Map(tree.nodes.map((node) => [node.id, node]))
  const kids = new Map<string, TaxonomyNode[]>()
  const orphans: TaxonomyNode[] = []
  for (const node of tree.nodes) {
    const parent = node.parent_id ? byId.get(node.parent_id) : undefined
    if (node.level !== 'theme' && (!parent || parent.level !== PARENT_LEVEL[node.level])) {
      orphans.push(node)
      continue
    }
    if (parent) kids.set(parent.id, [...(kids.get(parent.id) ?? []), node])
  }
  const level = (wanted: TaxonomyLevel) =>
    tree.nodes.filter((node) => node.level === wanted).sort(byWeight)
  return {
    tree,
    byId,
    children: (parentId) => (kids.get(parentId) ?? []).slice().sort(byWeight),
    themes: level('theme'),
    orphanCategories: orphans.filter((node) => node.level === 'category').sort(byWeight),
    orphanTopics: orphans.filter((node) => node.level === 'topic').sort(byWeight),
    level,
  }
}

function pathOf(index: TaxonomyIndex, node: TaxonomyNode): TaxonomyNode[] {
  const path: TaxonomyNode[] = []
  let parent = node.parent_id ? index.byId.get(node.parent_id) : undefined
  while (parent && path.length < 2) {
    path.unshift(parent)
    parent = parent.parent_id ? index.byId.get(parent.parent_id) : undefined
  }
  return path
}

function NodeSuccess({ node }: { node: TaxonomyNode }) {
  return <SuccessCell succeeded={node.health?.succeeded ?? 0} total={windowCount(node)} />
}

function behavioralFailures(node: TaxonomyNode): string {
  return rateText(node.health?.behavioral_failures ?? 0, node.health?.failures ?? 0)
}

function signalsPerConversation(node: TaxonomyNode): string {
  const health = node.health
  if (!health?.conversations) return '—'
  const total = Object.values(health.signals).reduce((sum, count) => sum + count, 0)
  if (total === 0) return '0'
  const counts = `${fmtN(total)} in ${fmtN(health.conversations)}`
  if (health.conversations < MIN_RATE_COUNT) return counts
  return `${formatNumber(total / health.conversations, { digits: 1, fixed: true })} · ${counts}`
}

function trendWeek(week: NonNullable<TaxonomyNode['trend']>[number]): string {
  return `${Math.round((week.success_rate ?? 0) * 100)}% of ${fmtN(week.conversations)}`
}

export function trendText(node: TaxonomyNode): string {
  const weeks = node.trend ?? []
  if (!weeks.some((week) => week.conversations > 0)) return '—'
  const counted = weeks.filter((week) => !week.small_sample)
  if (counted.length < 2) return 'Too few'
  return `${trendWeek(counted[0]!)} → ${trendWeek(counted[counted.length - 1]!)}`
}

function healthHint(node: TaxonomyNode): string {
  const count = windowCount(node)
  if (count === 0) return 'None in this window'
  const succeeded = node.health?.succeeded ?? 0
  return [
    pluralize(count, 'conversation', 'conversations'),
    count < MIN_RATE_COUNT ? `${fmtN(succeeded)} succeeded` : `${pct(succeeded, count)}% success`,
  ].join(' · ')
}

function sumWindow(nodes: TaxonomyNode[]): number {
  return nodes.reduce((sum, node) => sum + windowCount(node), 0)
}

function nodeMatches(node: TaxonomyNode, term: string): boolean {
  return matchesAllTerms([nodeName(node), node.description ?? ''].join(' '), term)
}

interface Shown {
  groups: IndexGroup<TaxonomyNode>[]
  topics: (category: TaxonomyNode) => TaxonomyNode[]
  opened: (category: TaxonomyNode) => boolean
}

function shownTree(index: TaxonomyIndex, term: string, expanded: ReadonlySet<string>): Shown {
  const searching = term.trim().length > 0
  const topicsOf = (category: TaxonomyNode, inherited: boolean) => {
    const topics = index.children(category.id)
    if (!searching || inherited || nodeMatches(category, term)) return topics
    return topics.filter((topic) => nodeMatches(topic, term))
  }
  const visibleCategories = (categories: TaxonomyNode[], inherited: boolean) =>
    categories.filter(
      (category) =>
        !searching ||
        inherited ||
        nodeMatches(category, term) ||
        topicsOf(category, false).length > 0,
    )
  const groups: IndexGroup<TaxonomyNode>[] = []
  const inheritedBy = new Set<string>()
  for (const theme of index.themes) {
    const inherited = searching && nodeMatches(theme, term)
    const rows = visibleCategories(index.children(theme.id), inherited)
    if (searching && !inherited && rows.length === 0) continue
    if (inherited) for (const row of rows) inheritedBy.add(row.id)
    groups.push({
      key: theme.id,
      label: nodeName(theme),
      hint: healthHint(theme),
      countLabel: pluralize(rows.length, 'category', 'categories'),
      rows,
    })
  }
  const loose = visibleCategories(index.orphanCategories, false)
  if (loose.length)
    groups.push({
      key: NO_PARENT_GROUP,
      label: 'Not in a Theme yet',
      hint: `${pluralize(sumWindow(loose), 'conversation', 'conversations')} in this window`,
      countLabel: pluralize(loose.length, 'category', 'categories'),
      rows: loose,
    })
  const looseTopics = index.orphanTopics.filter((topic) => !searching || nodeMatches(topic, term))
  if (looseTopics.length)
    groups.push({
      key: `${NO_PARENT_GROUP}:topics`,
      label: 'Not in a Category yet',
      hint: `${pluralize(sumWindow(looseTopics), 'conversation', 'conversations')} in this window, counted under Unplaced`,
      countLabel: pluralize(looseTopics.length, 'topic', 'topics'),
      rows: looseTopics,
    })
  return {
    groups,
    topics: (category) => topicsOf(category, inheritedBy.has(category.id)),
    opened: (category) =>
      expanded.has(category.id) ||
      (searching && !nodeMatches(category, term) && topicsOf(category, false).length > 0),
  }
}

function taxonomyColumns(
  placed: number,
  shown: Shown,
  onToggle: (id: string) => void,
  trendRange: TrendRange,
): Column<TaxonomyNode>[] {
  return [
    {
      id: 'name',
      header: 'Category / Topic',
      col: { width: '30%' },
      cell: (node) => {
        const topics = node.level === 'category' ? shown.topics(node) : []
        const meta = [
          node.level === 'category' ? pluralize(topics.length, 'topic', 'topics') : null,
          node.status === 'dormant' ? 'quiet' : null,
          windowCount(node) === 0 ? 'none in this window' : null,
        ]
          .filter(Boolean)
          .join(' · ')
        return (
          <ResourceName
            title={nodeName(node)}
            meta={meta || undefined}
            nested={node.level === 'topic' && Boolean(node.parent_id)}
            alignWithExpand={node.level === 'topic'}
            expand={
              node.level === 'category' && topics.length > 0
                ? {
                    open: shown.opened(node),
                    onToggle: () => onToggle(node.id),
                    label: `Show topics in ${nodeName(node)}`,
                  }
                : undefined
            }
          />
        )
      },
    },
    {
      id: 'conversations',
      header: 'Conversations',
      cell: (node) => fmtN(node.health?.conversations),
    },
    {
      id: 'share',
      header: 'Share',
      cell: (node) => (windowCount(node) ? `${pct(windowCount(node), placed)}%` : '—'),
    },
    { id: 'success', header: 'Success', cell: (node) => <NodeSuccess node={node} /> },
    {
      id: 'trend',
      header: trendHeader(trendRange),
      cell: trendText,
      compact: 'hide',
      hideBelow: 900,
    },
    {
      id: 'behavioral',
      header: 'Behavioral failures',
      cell: behavioralFailures,
      compact: 'hide',
      hideBelow: 1100,
    },
    {
      id: 'signals',
      header: 'Memory signals',
      headTitle:
        'Times people taught or corrected the assistant, or needed knowledge nobody wrote down',
      cell: signalsPerConversation,
      compact: 'hide',
      hideBelow: 1100,
    },
  ]
}

export function TaxonomyTable({
  index,
  trendRange,
  term,
  selectedId,
  onOpen,
  onClear,
}: {
  index: TaxonomyIndex
  trendRange: TrendRange
  term: string
  selectedId: string | null
  onOpen: (node: TaxonomyNode) => void
  onClear: () => void
}) {
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())
  const toggle = (id: string) =>
    setExpanded((current) => {
      const next = new Set(current)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  const shown = shownTree(index, term, expanded)
  const total = index.tree.nodes.length
  return (
    <IndexBody<TaxonomyNode>
      columns={taxonomyColumns(sumWindow(index.level('category')), shown, toggle, trendRange)}
      rows={shown.groups.flatMap((group) => group.rows)}
      groups={shown.groups}
      rowKey={(node) => node.id}
      nested={(node) =>
        node.level === 'category' && shown.opened(node) ? { rows: shown.topics(node) } : undefined
      }
      selectedKey={selectedId}
      state={total === 0 ? 'empty' : shown.groups.length === 0 ? 'nothing_found' : 'ready'}
      tableClassName="ds-table"
      onRowActivate={onOpen}
      onClear={onClear}
      messages={{
        loading: 'Loading the Conversation Taxonomy…',
        empty: 'No Conversation Topics are named yet. They appear after the next topic refit.',
        nothingFound: 'No Themes, Categories or Topics match.',
      }}
    />
  )
}

export function taxonomyFacts(index: TaxonomyIndex, topics: TopicsOverview | undefined): Fact[] {
  const { placement, run } = index.tree
  return [
    {
      label: 'Last grouped',
      value: run?.completed_at ? <Timestamp value={run.completed_at} /> : 'never',
    },
    { label: 'How', value: run ? fitModeLabel(run.fit_mode) : '—' },
    { label: 'Topics', value: fmtN(index.level('topic').length) },
    ...(topics?.available ? runFacts(topics).slice(4) : []),
    { label: 'Placed, all time', value: fmtN(placement.placed) },
    { label: 'Unplaced, all time', value: fmtN(placement.unplaced) },
    { label: 'Probe & test, all time', value: fmtN(placement.probe) },
  ]
}

export function taxonomyFind(index: TaxonomyIndex, term: string, setTerm: (term: string) => void) {
  const count = index.tree.nodes.length
  if (count <= QUICK_FILTER_THRESHOLD) return null
  return (
    <ListSearch
      count={count}
      noun={{ one: 'Theme, Category or Topic', other: 'Themes, Categories and Topics' }}
      value={term}
      onChange={setTerm}
    />
  )
}

type Confirming = 'rebuild' | 'refit' | null

export function TaxonomyActions({
  client,
  topics,
}: {
  client: SessionAnalysisApi
  topics: TopicsOverview | undefined
}) {
  const queryClient = useQueryClient()
  const [confirming, setConfirming] = useState<Confirming>(null)
  const done = () => {
    setConfirming(null)
    void queryClient.invalidateQueries({ queryKey: ['admin-session-analysis'] })
  }
  const rebuild = useMutation({
    mutationFn: () => client.rebuild(),
    onSuccess: (result) => {
      if (result.status === 'enqueued')
        toast.success('Rebuild queued. Categories and Themes update when it finishes.')
      else toast.info(result.reason || 'Rebuild skipped.')
      done()
    },
    onError: (error) => {
      setConfirming(null)
      toast.error(`Could not queue the rebuild: ${errorDetail(error)}`)
    },
  })
  const refit = useMutation({
    mutationFn: () => client.refit(true),
    onSuccess: (result) => {
      if (result.status === 'enqueued')
        toast.success(
          'Refit from scratch queued. Topics are matched to the taxonomy when it finishes.',
        )
      else toast.info(result.reason || 'Refit skipped.')
      done()
    },
    onError: (error) => {
      setConfirming(null)
      toast.error(`Could not start the refit: ${errorDetail(error)}`)
    },
  })
  const items: OverflowMenuItem[] = [
    { label: 'Rebuild Categories and Themes…', onSelect: () => setConfirming('rebuild') },
    {
      label: 'Refit Topics from scratch…',
      onSelect: () => setConfirming('refit'),
      disabled: !topics?.refit_available,
      disabledReason: !topics
        ? 'Loading topics…'
        : (topics.refit_reason ?? 'Refit is not available.'),
    },
  ]
  return (
    <>
      <OverflowMenu label="Conversation Taxonomy actions" items={items} />
      <ConfirmAction
        open={confirming === 'rebuild'}
        title="Rebuild Categories and Themes?"
        body="The Topics are grouped again with the current Categories and Themes in view. Renamed and pinned nodes stay where they are, and every change shows under What changed."
        confirmLabel="Rebuild"
        busyLabel="Queuing…"
        busy={rebuild.isPending}
        tone="primary"
        onCancel={() => setConfirming(null)}
        onConfirm={() => rebuild.mutate()}
      />
      <ConfirmAction
        open={confirming === 'refit'}
        title="Refit Topics from scratch?"
        body="A refit from scratch groups every analyzed conversation again instead of starting from the current Topics. The new topics are matched to the existing ones, so names that still fit are kept."
        confirmLabel="Refit"
        busyLabel="Queuing…"
        busy={refit.isPending}
        tone="primary"
        onCancel={() => setConfirming(null)}
        onConfirm={() => refit.mutate()}
      />
    </>
  )
}

function field(payload: Record<string, unknown> | null | undefined, key: string): string | null {
  const value = payload?.[key]
  return typeof value === 'string' ? value : null
}

const CREATION_PASS_MS = 3_600_000

function completesCreation(event: TaxonomyEvent, created: TaxonomyEvent): boolean {
  if (event.node_id !== created.node_id || event.actor_user_id) return false
  const gap = Date.parse(event.created_at) - Date.parse(created.created_at)
  if (gap < 0 || gap > CREATION_PASS_MS) return false
  if (event.kind === 'renamed') return !field(event.before, 'name')
  if (event.kind === 'moved') return !field(event.before, 'parent_id')
  return event.kind === 'description_changed' && !field(event.before, 'description')
}

function creationParts(events: TaxonomyEvent[], created: TaxonomyEvent): TaxonomyEvent[] {
  const kinds = new Set<string>()
  return events
    .filter((event) => completesCreation(event, created))
    .sort((a, b) => Date.parse(a.created_at) - Date.parse(b.created_at))
    .filter((event) => {
      if (kinds.has(event.kind)) return false
      kinds.add(event.kind)
      return true
    })
}

export function foldCreations(events: TaxonomyEvent[]): TaxonomyEvent[] {
  const folded = new Set<TaxonomyEvent>()
  const rows = events.map((event) => {
    if (event.kind !== 'created' || event.actor_user_id) return event
    const parts = creationParts(events, event)
    for (const part of parts) folded.add(part)
    const after = Object.assign({}, ...parts.map((part) => part.after), event.after, {
      name:
        parts.map((part) => field(part.after, 'name')).find(Boolean) ?? field(event.after, 'name'),
    })
    return { ...event, after }
  })
  return rows.filter((event) => !folded.has(event))
}

function eventNames(events: TaxonomyEvent[]): Map<string, string> {
  const names = new Map<string, string>()
  for (const event of events) {
    const name = field(event.after, 'name')
    if (name && !names.has(event.node_id)) names.set(event.node_id, name)
  }
  return names
}

export function eventTitle(
  index: TaxonomyIndex,
  event: TaxonomyEvent,
  names: Map<string, string> = new Map(),
): string {
  const named = (id: string | null | undefined, fallback: string) => {
    const node = id ? index.byId.get(id) : undefined
    const name = node ? nodeName(node) : id ? names.get(id) : undefined
    return name ? `“${name}”` : fallback
  }
  const node = index.byId.get(event.node_id)
  const self = named(
    event.node_id,
    node ? `a ${LEVEL_WORD[node.level]}` : 'a Theme, Category or Topic',
  )
  switch (event.kind) {
    case 'created': {
      const placed = field(event.after, 'parent_id')
      const where = placed ? ` in ${named(placed, 'another one')}` : ''
      return `${node ? `New ${LEVEL_WORD[node.level]}` : 'New'}: ${self}${where}`
    }
    case 'renamed': {
      const before = field(event.before, 'name')
      const after = field(event.after, 'name') ?? 'unnamed'
      return before ? `Renamed “${before}” to “${after}”` : `Named “${after}”`
    }
    case 'description_changed':
      return `Updated the description of ${self}`
    case 'moved': {
      const parent = field(event.after, 'parent_id')
      if (parent) return `Moved ${self} to ${named(parent, 'another one')}`
      const lost = node ? PARENT_LEVEL[node.level] : undefined
      return `${self} lost its ${lost ? LEVEL_WORD[lost] : 'parent'}`
    }
    case 'merged':
      return `Merged ${self} into ${named(event.related_node_id, 'another one')}`
    case 'split':
      return `${self} split off ${named(event.related_node_id, 'another one')}`
    case 'dormant':
      return `${self} went quiet`
    case 'reactivated':
      return `${self} is back`
    case 'retired':
      return `Retired ${self}`
    default:
      return `${humanize(event.kind)} ${self}`
  }
}

function actorText(event: TaxonomyEvent): string {
  return event.actor_user_id ? 'by an admin' : 'automatically'
}

function eventTarget(index: TaxonomyIndex, event: TaxonomyEvent): string {
  return index.byId.has(event.node_id) ? event.node_id : (event.related_node_id ?? event.node_id)
}

function eventItems(
  index: TaxonomyIndex,
  events: TaxonomyEvent[],
  onOpen: (nodeId: string) => void,
): ActivityRowItem[] {
  const now = new Date()
  const names = eventNames(events)
  return foldCreations(events).map((event) => ({
    id: event.id,
    tone: 'ready',
    title: eventTitle(index, event, names),
    context: actorText(event),
    when: relativeAgo(event.created_at, now),
    onOpen: () => onOpen(eventTarget(index, event)),
  }))
}

function isoDay(date: Date): string {
  return date.toISOString().slice(0, 10)
}

export function changesRange(search: SaSearch): DateRangeValue {
  return {
    since: search.since ?? isoDay(new Date(Date.now() - 7 * 86_400_000)),
    until: search.until ?? '',
  }
}

export function useTaxonomyEvents(
  client: SessionAnalysisApi,
  range: DateRangeValue,
  enabled: boolean,
) {
  return useQuery({
    queryKey: [...TAXONOMY_KEY, 'events', range.since, range.until],
    queryFn: () =>
      client.events({
        since: range.since || undefined,
        until: range.until ? dayAfter(range.until) : undefined,
        limit: EVENTS_LIMIT,
      }),
    placeholderData: keepPreviousData,
    enabled,
  })
}

export function ChangesControls({
  range,
  onRange,
  count,
  term,
  setTerm,
}: {
  range: DateRangeValue
  onRange: (range: DateRangeValue) => void
  count: number
  term: string
  setTerm: (term: string) => void
}) {
  return (
    <>
      {count > QUICK_FILTER_THRESHOLD && (
        <ListSearch
          count={count}
          noun={{ one: 'change', other: 'changes' }}
          value={term}
          onChange={setTerm}
        />
      )}
      <DateRangeFilter value={range} onChange={onRange} placeholder="Since" />
    </>
  )
}

export function ChangesList({
  index,
  query,
  term,
  onOpen,
}: {
  index: TaxonomyIndex
  query: ReturnType<typeof useTaxonomyEvents>
  term: string
  onOpen: (nodeId: string) => void
}) {
  if (query.isPending) return <StateView state="loading" message="Loading what changed…" />
  if (query.isError) return <LoadFailed what="what changed" query={query} />
  const names = eventNames(query.data)
  const items = foldCreations(query.data).filter((event) =>
    matchesAllTerms([eventTitle(index, event, names), actorText(event)].join(' '), term),
  )
  if (query.data.length === 0)
    return (
      <StateView
        state="empty"
        message="Nothing changed in this range. Pick an earlier date to see older changes."
      />
    )
  if (items.length === 0) return <StateView state="nothing_found" message="No changes match." />
  return (
    <>
      {query.data.length >= EVENTS_LIMIT && (
        <Note tone="neutral">
          {`Only the newest ${fmtN(EVENTS_LIMIT)} changes in this range are shown. Set an end date to see older ones.`}
        </Note>
      )}
      <ActivityList
        search={{
          elsewhere:
            'The page search above filters the changes loaded for the date range; a note says when the range holds more than are loaded.',
        }}
        label="Conversation Taxonomy changes"
        layout="feed"
        items={items}
        id={(event) => event.id}
        moment={(event) => event.created_at}
        status={() => ({ tone: 'ready' })}
        title={(event) => eventTitle(index, event, names)}
        tag={actorText}
        onActivate={(event) => onOpen(eventTarget(index, event))}
      />
    </>
  )
}

type Edit =
  | { kind: 'rename'; name: string; description: string | null }
  | { kind: 'move'; parentId: string }
  | { kind: 'merge'; intoId: string }
  | { kind: 'retire' }

function editMessage(edit: Edit, node: TaxonomyNode, index: TaxonomyIndex | null): string {
  if (edit.kind === 'rename') return `Renamed to “${edit.name}”.`
  if (edit.kind === 'retire') return `Retired “${nodeName(node)}”.`
  const target = index?.byId.get(edit.kind === 'move' ? edit.parentId : edit.intoId)
  const name = target ? `“${nodeName(target)}”` : 'the one you chose'
  return edit.kind === 'move'
    ? `Moved “${nodeName(node)}” to ${name}.`
    : `Merged “${nodeName(node)}” into ${name}.`
}

function editErrorText(error: unknown): string {
  const detail = error instanceof ApiError ? error.detail : undefined
  const message =
    detail && typeof detail === 'object' ? (detail as { message?: unknown }).message : undefined
  if (typeof message !== 'string' || message.trim() === '') return humanError(error)
  const text = message.trim().charAt(0).toUpperCase() + message.trim().slice(1)
  return /[.!?]$/.test(text) ? text : `${text}.`
}

function RenameDialog({
  node,
  busy,
  error,
  onCancel,
  onSave,
}: {
  node: TaxonomyNode
  busy: boolean
  error: unknown
  onCancel: () => void
  onSave: (name: string, description: string | null) => void
}) {
  const server = placeErrors(error, { name: [], description: [] })
  const nameId = useId()
  const descriptionId = useId()
  const [name, setName] = useState(node.name ?? '')
  const [description, setDescription] = useState(node.description ?? '')
  const valid = name.trim().length > 0
  return (
    <DialogShell
      open
      title={`Rename this ${LEVEL_WORD[node.level]}`}
      body={`A renamed ${LEVEL_WORD[node.level]} keeps its name through later refits and rebuilds.`}
      initialFocusId={nameId}
      error={server.rest && editErrorText(error)}
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            disabled={busy}
            disabledReason={valid ? undefined : 'Enter a name.'}
            onClick={() => onSave(name.trim(), description.trim() || null)}
          >
            {busy ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <FormGroup state={server.at('name') ? 'error' : 'default'}>
        <Label htmlFor={nameId}>Name</Label>
        <TextInput id={nameId} value={name} maxLength={120} onValueChange={setName} />
        {server.at('name') && <FormGroup.Error role="alert">{server.at('name')}</FormGroup.Error>}
      </FormGroup>
      <FormGroup state={server.at('description') ? 'error' : 'default'}>
        <Label htmlFor={descriptionId}>Description</Label>
        <Textarea
          id={descriptionId}
          minRows={2}
          maxRows={5}
          maxLength={600}
          value={description}
          onValueChange={setDescription}
        />
        {server.at('description') && (
          <FormGroup.Error role="alert">{server.at('description')}</FormGroup.Error>
        )}
      </FormGroup>
    </DialogShell>
  )
}

function PickDialog({
  title,
  body,
  label,
  confirmLabel,
  candidates,
  busy,
  error,
  onCancel,
  onPick,
}: {
  title: string
  body: string
  label: string
  confirmLabel: string
  candidates: TaxonomyNode[]
  busy: boolean
  error: string | undefined
  onCancel: () => void
  onPick: (id: string) => void
}) {
  const [picked, setPicked] = useState(candidates[0]?.id ?? '')
  return (
    <DialogShell
      open
      size="large"
      title={title}
      body={body}
      error={error}
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            disabled={busy}
            disabledReason={picked ? undefined : 'Pick one first.'}
            onClick={() => onPick(picked)}
          >
            {busy ? 'Saving…' : confirmLabel}
          </Button>
        </>
      }
    >
      {candidates.length === 0 ? (
        <StateView state="empty" message="There is nothing else at this level to choose." />
      ) : (
        <ChoiceList
          label={label}
          value={picked}
          onChange={setPicked}
          items={candidates.map((candidate) => ({
            value: candidate.id,
            title: nodeName(candidate),
            description: candidate.description ?? undefined,
            detail: `${pluralize(candidate.conversations, 'conversation', 'conversations')}, all time`,
            searchText: [nodeName(candidate), candidate.description ?? ''].join(' '),
          }))}
        />
      )}
    </DialogShell>
  )
}

function EditDialogs({
  node,
  index,
  editing,
  busy,
  error,
  onCancel,
  onEdit,
}: {
  node: TaxonomyNode
  index: TaxonomyIndex | null
  editing: Edit['kind'] | null
  busy: boolean
  error: unknown
  onCancel: () => void
  onEdit: (edit: Edit) => void
}) {
  const name = `“${nodeName(node)}”`
  const parentLevel = PARENT_LEVEL[node.level]
  if (editing === 'rename')
    return (
      <RenameDialog
        node={node}
        busy={busy}
        error={error}
        onCancel={onCancel}
        onSave={(next, description) => onEdit({ kind: 'rename', name: next, description })}
      />
    )
  if (editing === 'move' && parentLevel)
    return (
      <PickDialog
        title={`Move ${name}`}
        body={`Pick the ${LEVEL_WORD[parentLevel]} it belongs under. Its conversations move with it.`}
        label={`${LEVEL_WORD[parentLevel]} to move under`}
        confirmLabel="Move"
        candidates={(index?.level(parentLevel) ?? []).filter(
          (candidate) => candidate.status === 'active' && candidate.id !== node.parent_id,
        )}
        busy={busy}
        error={error ? editErrorText(error) : undefined}
        onCancel={onCancel}
        onPick={(parentId) => onEdit({ kind: 'move', parentId })}
      />
    )
  if (editing === 'merge')
    return (
      <PickDialog
        title={`Merge ${name} into…`}
        body={`${name} goes away and everything under it moves to the ${LEVEL_WORD[node.level]} you pick.`}
        label={`${LEVEL_WORD[node.level]} to keep`}
        confirmLabel="Merge"
        candidates={(index?.level(node.level) ?? []).filter(
          (candidate) => candidate.id !== node.id,
        )}
        busy={busy}
        error={error ? editErrorText(error) : undefined}
        onCancel={onCancel}
        onPick={(intoId) => onEdit({ kind: 'merge', intoId })}
      />
    )
  if (editing === 'retire')
    return (
      <ConfirmAction
        open
        title={`Retire ${name}?`}
        body={
          node.level === 'topic'
            ? 'Its conversations are Unplaced until the next refit places them again.'
            : `Everything under it loses its ${LEVEL_WORD[node.level]}, so its conversations are Unplaced until the next naming pass places them again.`
        }
        confirmLabel="Retire"
        busyLabel="Retiring…"
        busy={busy}
        onCancel={onCancel}
        onConfirm={() => onEdit({ kind: 'retire' })}
      />
    )
  return null
}

function healthFacts(node: TaxonomyNode): Fact[] {
  const health = node.health
  return [
    { label: 'Conversations', value: fmtN(health?.conversations) },
    { label: 'People', value: health ? fmtN(health.users) : '—' },
    { label: 'Success', value: <NodeSuccess node={node} /> },
    { label: 'Behavioral failures', value: behavioralFailures(node) },
    { label: 'Memory signals per conversation', value: signalsPerConversation(node) },
    { label: 'Weekly trend', value: trendText(node) },
    { label: 'Conversations, all time', value: fmtN(node.conversations) },
  ]
}

function conversationsHref(node: TaxonomyNode, search: SaSearch, filter: SaSearch): string {
  return hrefFor({
    view: 'conversations',
    days: search.days,
    [node.level]: node.id,
    ...filter,
  })
}

function countFacts(
  counts: Record<string, number>,
  href: (kind: string) => string,
  hint: string,
): Fact[] {
  return Object.entries(counts)
    .filter(([, count]) => count > 0)
    .map(([kind, count]) => ({
      label: sentenceWord(kind),
      value: (
        <AppLink href={href(kind)} title={hint}>
          {fmtN(count)}
        </AppLink>
      ),
    }))
}

function failureFacts(node: TaxonomyNode, search: SaSearch): Fact[] {
  return countFacts(
    node.health?.failure_types ?? {},
    (failure) => conversationsHref(node, search, { failure }),
    'Show these conversations',
  )
}

function memoryFacts(node: TaxonomyNode, search: SaSearch): Fact[] {
  const health = node.health
  if (!health) return []
  const reached = rateText(health.attributed_conversations, health.conversations)
  return [
    ...countFacts(
      health.signals,
      (signal) => conversationsHref(node, search, { signal: signal as MemorySignalKind }),
      'Show the conversations that raised these signals',
    ),
    {
      label: 'Reached by a memory item',
      value: health.attributed_conversations ? (
        <AppLink href={conversationsHref(node, search, { memory: 'reached' })}>{reached}</AppLink>
      ) : (
        reached
      ),
    },
  ]
}

function memoryReachFacts(node: TaxonomyNode): Fact[] {
  const impact = node.impact
  if (!impact?.attributed) return []
  return [
    {
      label: 'With a memory item',
      value: rateText(impact.attributed_succeeded, impact.attributed),
    },
    {
      label: 'Without one, same Topics',
      value: rateText(impact.unattributed_succeeded, impact.unattributed),
    },
  ]
}

function NodeChildren({
  index,
  node,
  onOpen,
}: {
  index: TaxonomyIndex | null
  node: TaxonomyNode
  onOpen: (nodeId: string) => void
}) {
  const [term, setTerm] = useState('')
  const level = CHILD_LEVEL[node.level]
  if (!level || !index) return null
  const children = index.children(node.id)
  if (children.length === 0) return null
  const shown = children.filter((child) => nodeMatches(child, term))
  return (
    <SidePanelSection
      title={`${LEVEL_WORD[level] === 'Category' ? 'Categories' : 'Topics'} (${fmtN(children.length)})`}
      end={
        children.length > QUICK_FILTER_THRESHOLD ? (
          <ListSearch
            count={children.length}
            noun={{ one: level, other: LEVEL_PLURAL[level] }}
            value={term}
            onChange={setTerm}
          />
        ) : undefined
      }
    >
      <IndexBody<TaxonomyNode>
        columns={[
          {
            id: 'name',
            header: LEVEL_WORD[level],
            cell: (child) => <ResourceName title={nodeName(child)} />,
          },
          {
            id: 'conversations',
            header: 'Conversations',
            cell: (child) => fmtN(child.health?.conversations),
          },
          {
            id: 'success',
            header: 'Success',
            cell: (child) => <NodeSuccess node={child} />,
          },
        ]}
        rows={shown}
        rowKey={(child) => child.id}
        state={shown.length === 0 ? 'nothing_found' : 'ready'}
        tableClassName="ds-table"
        onRowActivate={(child) => onOpen(child.id)}
        onClear={() => setTerm('')}
        messages={{
          loading: 'Loading…',
          empty: '',
          nothingFound: `No ${LEVEL_PLURAL[level]} match.`,
        }}
      />
    </SidePanelSection>
  )
}

function NodeConversations({
  node,
  rows,
  total,
  search,
}: {
  node: TaxonomyNode
  rows: TaxonomyConversation[]
  total: number
  search: SaSearch
}) {
  const filtered = hrefFor({
    view: 'conversations',
    days: search.days,
    [node.level]: node.id,
  })
  const days = search.days ?? 30
  return (
    <SidePanelSection
      title={node.level === 'topic' ? 'Most typical conversations' : 'Conversations'}
      description="From all time, not only this window."
      end={
        total > 0 ? (
          <AppLink href={filtered}>{`Show the last ${days} days in Conversations`}</AppLink>
        ) : undefined
      }
    >
      <IndexBody<TaxonomyConversation>
        columns={[
          {
            id: 'conversation',
            header: 'Conversation',
            cell: (row) => (
              <TitleCell
                href={hrefFor({
                  ...search,
                  view: 'conversations',
                  node: undefined,
                  thread: row.thread_id,
                  source: row.source as 'chat' | 'analyst',
                })}
                title={row.task_label || '(no label)'}
                description={row.task_summary || 'No summary produced.'}
              />
            ),
          },
          {
            id: 'outcome',
            header: 'Outcome',
            cell: (row) => <OutcomeChip succeeded={row.task_succeeded} />,
          },
        ]}
        rows={rows}
        rowKey={(row) => `${row.source}/${row.thread_id}`}
        state={rows.length === 0 ? 'empty' : 'ready'}
        tableClassName="ds-table"
        messages={{ loading: 'Loading…', empty: 'No conversations are placed here yet.' }}
      />
    </SidePanelSection>
  )
}

function NodeHistory({
  client,
  index,
  nodeId,
  onOpen,
}: {
  client: SessionAnalysisApi
  index: TaxonomyIndex | null
  nodeId: string
  onOpen: (nodeId: string) => void
}) {
  const query = useQuery({
    queryKey: [...TAXONOMY_KEY, 'events', 'node', nodeId],
    queryFn: () => client.events({ node_id: nodeId }),
  })
  return (
    <SidePanelSection title="History">
      {query.isPending ? (
        <StateView state="loading" message="Loading the history…" />
      ) : query.isError ? (
        <LoadFailed what="the history" query={query} />
      ) : query.data.length === 0 || !index ? (
        <StateView state="empty" message="No changes recorded yet." />
      ) : (
        <ActivityList
          search={{
            debt: 'Loads at most 200 changes of a node; the history endpoint has no search over older ones.',
          }}
          label="History"
          layout="compact"
          items={eventItems(index, query.data, onOpen)}
        />
      )}
    </SidePanelSection>
  )
}

export function NodePanel({
  client,
  index,
  nodeId,
  days,
  search,
  onOpen,
  onClose,
}: {
  client: SessionAnalysisApi
  index: TaxonomyIndex | null
  nodeId: string | null
  days: number
  search: SaSearch
  onOpen: (nodeId: string) => void
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const [editing, setEditing] = useState<Edit['kind'] | null>(null)
  const detail = useQuery({
    queryKey: [...TAXONOMY_KEY, 'node', nodeId, days],
    queryFn: () => client.node(nodeId!, days),
    enabled: nodeId !== null,
  })
  const listed = nodeId ? index?.byId.get(nodeId) : undefined
  const node: TaxonomyNode | undefined = detail.data
    ? { ...detail.data.node, trend: listed?.trend ?? detail.data.node.trend }
    : listed
  const edit = useMutation({
    mutationFn: (change: Edit) => {
      const id = nodeId!
      if (change.kind === 'rename') return client.rename(id, change.name, change.description)
      if (change.kind === 'move') return client.move(id, change.parentId)
      if (change.kind === 'merge') return client.merge(id, change.intoId)
      return client.retire(id)
    },
    meta: { errorShownInline: true },
    onError: (error, change) => {
      if (change.kind !== 'retire') return
      setEditing(null)
      toast.error(`Could not retire it: ${errorDetail(error)}`)
    },
    onSuccess: (_result, change) => {
      if (node) toast.success(editMessage(change, node, index))
      setEditing(null)
      void queryClient.invalidateQueries({ queryKey: ['admin-session-analysis'] })
      if (change.kind === 'merge') onOpen(change.intoId)
      if (change.kind === 'retire') onClose()
    },
  })
  const cancel = () => {
    setEditing(null)
    edit.reset()
  }
  const live = node && (node.status === 'active' || node.status === 'dormant')
  const menu: OverflowMenuItem[] = live
    ? [
        { label: 'Rename…', onSelect: () => setEditing('rename') },
        ...(PARENT_LEVEL[node.level]
          ? [{ label: 'Move…', onSelect: () => setEditing('move') }]
          : []),
        { label: 'Merge into…', onSelect: () => setEditing('merge') },
        { label: 'Retire…', onSelect: () => setEditing('retire'), danger: true },
      ]
    : []
  const path = detail.data?.path ?? (node && index ? pathOf(index, node) : [])
  const subtitle: ReactNode = node
    ? [LEVEL_WORD[node.level], ...path.map(nodeName), node.name_pinned ? 'named by an admin' : null]
        .filter(Boolean)
        .join(' · ')
    : undefined
  return (
    <SidePanel
      open={nodeId !== null}
      onOpenChange={(open) => !open && onClose()}
      title={node ? nodeName(node) : ''}
      subtitle={subtitle}
      size="wide"
      lockEscape={editing !== null}
      bar={{ menu }}
    >
      {detail.isPending && !node ? (
        <StateView state="loading" message="Loading the detail…" />
      ) : detail.isError && !node ? (
        <LoadFailed what="the detail" query={detail} />
      ) : node ? (
        <>
          <SidePanelSection
            title={`Health, last ${days} days`}
            description={node.description ?? undefined}
          >
            <FactList layout="columns" facts={healthFacts(node)} />
          </SidePanelSection>
          {failureFacts(node, search).length > 0 && (
            <SidePanelSection title={`Failures by type, last ${days} days`}>
              <FactList layout="columns" facts={failureFacts(node, search)} />
            </SidePanelSection>
          )}
          {memoryFacts(node, search).length > 0 && (
            <SidePanelSection
              title="Memory"
              description={`Memory signals the conversations here raised in the last ${days} days, by kind.`}
            >
              <FactList layout="columns" facts={memoryFacts(node, search)} />
            </SidePanelSection>
          )}
          {memoryReachFacts(node).length > 0 && (
            <SidePanelSection
              title="Success with and without a memory item"
              description="Not a measure of effect. Who a memory item reaches isn't random, so these groups can differ in other ways, and an item reaching a conversation doesn't mean it was used."
            >
              <FactList layout="columns" facts={memoryReachFacts(node)} />
            </SidePanelSection>
          )}
          <NodeChildren index={index} node={node} onOpen={onOpen} />
          {detail.data ? (
            <NodeConversations
              node={node}
              rows={detail.data.conversations}
              total={detail.data.conversations_total}
              search={search}
            />
          ) : (
            <SidePanelSection title="Conversations">
              {detail.isError ? (
                <LoadFailed what="the conversations" query={detail} />
              ) : (
                <StateView state="loading" message="Loading the conversations…" />
              )}
            </SidePanelSection>
          )}
          <NodeHistory client={client} index={index} nodeId={node.id} onOpen={onOpen} />
          <EditDialogs
            key={`${node.id}:${editing ?? ''}`}
            node={node}
            index={index}
            editing={editing}
            busy={edit.isPending}
            error={edit.error}
            onCancel={cancel}
            onEdit={(change) => edit.mutate(change)}
          />
        </>
      ) : null}
    </SidePanel>
  )
}
