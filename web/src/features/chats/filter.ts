import {
  daysFrom,
  groupByPeriod,
  recencyLabel,
  toDate,
  type ConversationGroup,
  type Facet,
  type FacetSelection,
  type IndexOrdering,
} from '../../patterns'
import type { AskIntent, AskVocabulary } from '../../patterns/askQuery'
import type { ChatFacetOption, ChatRow, ChatsList, ChatView } from './types'

export const VIEWS: { id: ChatView; label: string; empty: string }[] = [
  { id: 'all', label: 'All', empty: 'No conversations yet.' },
  { id: 'active', label: 'Active', empty: 'No active conversations.' },
  { id: 'archived', label: 'Archived', empty: 'Nothing archived.' },
  { id: 'pinned', label: 'Pinned', empty: 'Nothing pinned. Pin a chat you keep coming back to.' },
  { id: 'shared', label: 'Shared', empty: 'No shared conversations.' },
]

const CLASSIC_ORDER: readonly ChatView[] = ['active', 'pinned', 'shared', 'archived', 'all']

export const CLASSIC_VIEWS = CLASSIC_ORDER.map((id) => VIEWS.find((v) => v.id === id)!)

export function inView(row: ChatRow, view: ChatView): boolean {
  switch (view) {
    case 'all':
      return true
    case 'archived':
      return row.archived
    case 'pinned':
      return row.pinned && !row.archived
    case 'shared':
      return row.shared && !row.archived
    default:
      return !row.archived
  }
}

export function viewCounts(rows: ChatRow[]): Record<ChatView, number> {
  const counts = { active: 0, pinned: 0, shared: 0, archived: 0, all: 0 }
  for (const row of rows) for (const v of VIEWS) if (inView(row, v.id)) counts[v.id] += 1
  return counts
}

export const AUTOMATED = 'Automated'

export const ACTIVE_WINDOWS: readonly { label: string; days: number }[] = [
  { label: 'Today', days: 1 },
  { label: 'Last 7 days', days: 7 },
  { label: 'Last 30 days', days: 30 },
  { label: 'Last 90 days', days: 90 },
  { label: 'Last year', days: 365 },
]

function optionFacet(
  key: 'agent' | 'surface',
  label: string,
  options: string[],
  values: (row: ChatRow) => string[],
): Facet<ChatRow> {
  return { key, label, values, options, order: options }
}

function activeFacet(now: Date): Facet<ChatRow> {
  const labels = ACTIVE_WINDOWS.map((w) => w.label)
  return {
    key: 'active',
    label: 'Active',
    single: true,
    values: (row) => {
      const at = toDate(row.updated_iso)
      if (!at) return []
      const ago = -daysFrom(at, now)
      return ACTIVE_WINDOWS.filter((w) => ago < w.days).map((w) => w.label)
    },
    options: labels,
    order: labels,
  }
}

function classicOptionFacet(
  key: 'agent' | 'surface',
  label: string,
  options: ChatFacetOption[],
  value: (row: ChatRow) => string,
): Facet<ChatRow> {
  const labels = new Map(options.map((o) => [o.key, o.label]))
  const shown = options.map((o) => o.label)
  return {
    key,
    label,
    values: (row) => [labels.get(value(row)) ?? value(row)],
    options: shown,
    order: shown,
  }
}

export function classicChatFacets(list: ChatsList | undefined): Facet<ChatRow>[] {
  if (!list) return []
  const facets: Facet<ChatRow>[] = []
  if (list.agent_options.length > 1)
    facets.push(classicOptionFacet('agent', 'Agent', list.agent_options, (r) => r.agent_key))
  if (list.surface_options.length > 1)
    facets.push(classicOptionFacet('surface', 'Source', list.surface_options, (r) => r.surface))
  return facets
}

export function chatFacets(
  list: ChatsList | undefined,
  now: Date,
  selection: FacetSelection = {},
): Facet<ChatRow>[] {
  if (!list) return []
  const facets: Facet<ChatRow>[] = []
  const agents = list.agent_options.map((o) => o.label)
  if (agents.length > 1 || (selection.agent?.length ?? 0) > 0)
    facets.push(optionFacet('agent', 'Agent', agents, (r) => [r.agent_label]))
  const automated = list.rows.some((r) => r.unattended)
  const sources = [...list.surface_options.map((o) => o.label), ...(automated ? [AUTOMATED] : [])]
  if (sources.length > 1 || (selection.surface?.length ?? 0) > 0)
    facets.push(
      optionFacet('surface', 'Source', sources, (r) => [
        r.surface_label,
        ...(r.unattended ? [AUTOMATED] : []),
      ]),
    )
  if (list.rows.length > 0) facets.push(activeFacet(now))
  return facets
}

const SOURCE_WORDS: Record<string, string> = {
  chat: 'chat',
  conversation: 'chat',
  slack: 'slack',
  teams: 'teams',
  cli: 'api',
  api: 'api',
  terminal: 'api',
  web: 'web',
  scheduled: AUTOMATED,
  automated: AUTOMATED,
}

const SURFACES_BY_WORD: Record<string, readonly string[]> = {
  slack: ['Slack DM', 'Slack thread'],
  teams: ['Teams DM'],
  api: ['CLI / API'],
  web: ['Web'],
  [AUTOMATED]: [AUTOMATED],
}

export function chatAskVocabulary(list: ChatsList | undefined): AskVocabulary {
  return {
    kinds: SOURCE_WORDS,
    people: (list?.agent_options ?? []).flatMap((o) => {
      const tail = o.label.split(/\s+/).slice(1).join(' ')
      return [{ id: o.label, name: o.label }, ...(tail ? [{ id: o.label, name: tail }] : [])]
    }),
    scopes: { pinned: 'pinned', archived: 'archived', shared: 'shared' },
    labels: { kind: 'Source', person: 'Agent', since: 'Active', text: 'Search' },
  }
}

export interface ChatAskResult {
  view: Exclude<ChatView, 'active'> | undefined
  agent: string | undefined
  source: string | undefined
  active: string | undefined
  q: string | undefined
}

export function chatAskSearch(intent: AskIntent): ChatAskResult {
  const view =
    intent.scope === 'pinned' || intent.scope === 'archived' || intent.scope === 'shared'
      ? intent.scope
      : undefined
  const window =
    intent.sinceDays === null
      ? undefined
      : ACTIVE_WINDOWS.find((w) => intent.sinceDays! <= w.days)?.label
  const sources = [...new Set(intent.kinds.flatMap((k) => SURFACES_BY_WORD[k] ?? []))]
  return {
    view,
    agent: intent.people.length > 0 ? [...new Set(intent.people)].join(',') : undefined,
    source: sources.length > 0 ? sources.join(',') : undefined,
    active: window,
    q: intent.text || undefined,
  }
}

export const chatSearchText = (row: ChatRow): string => row.search

function compare(a: string, b: string): number {
  return a.localeCompare(b, undefined, { sensitivity: 'base' })
}

const pinnedFirst =
  (order: (a: ChatRow, b: ChatRow) => number) =>
  (a: ChatRow, b: ChatRow): number =>
    Number(b.pinned) - Number(a.pinned) || order(a, b)

const byUpdated = (a: ChatRow, b: ChatRow) => compare(a.updated_iso, b.updated_iso)

export const ORDERINGS: IndexOrdering<ChatRow>[] = [
  { id: 'recent', label: 'Recent activity', compare: pinnedFirst((a, b) => byUpdated(b, a)) },
  { id: 'oldest', label: 'Oldest activity', compare: pinnedFirst(byUpdated) },
  { id: 'name', label: 'Name', compare: pinnedFirst((a, b) => compare(a.title, b.title)) },
  {
    id: 'agent',
    label: 'Agent',
    compare: pinnedFirst((a, b) => compare(a.agent_label, b.agent_label) || byUpdated(b, a)),
  },
]

export const PINNED_GROUP = 'pinned'

const BY_DAY: ReadonlySet<string> = new Set(['recent', 'oldest'])

export function chatGroups(
  rows: ChatRow[],
  ordering: string,
  view: ChatView,
  now: Date,
): ConversationGroup<ChatRow>[] {
  if (!BY_DAY.has(ordering)) return [{ key: 'all', rows }]
  const pinned = view === 'pinned' ? [] : rows.filter((r) => r.pinned)
  const rest = pinned.length > 0 ? rows.filter((r) => !r.pinned) : rows
  return [
    ...(pinned.length > 0 ? [{ key: PINNED_GROUP, label: 'Pinned', rows: pinned }] : []),
    ...groupByPeriod(rest, (r) => r.updated_iso, now, recencyLabel).map((period) => ({
      key: period.label,
      label: period.label,
      rows: period.items,
    })),
  ]
}
