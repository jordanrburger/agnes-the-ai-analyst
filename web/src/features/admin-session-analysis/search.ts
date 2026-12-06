import type { FacetSelection } from '../../patterns'
import { CATEGORY_ORDERINGS, type CategoryOrdering } from './overview'
import {
  CORPORA,
  MEMORY_SIGNALS,
  type Corpus,
  type FacetFlag,
  type FacetQuery,
  type MemorySignalKind,
  type StartedBy,
  TREND_RANGES,
  type TrendRange,
  WINDOWS,
} from './api'

export const VIEWS = ['overview', 'conversations', 'audit', 'sensitivity'] as const
export type View = (typeof VIEWS)[number]

export const FLAGS: readonly FacetFlag[] = [
  'low_confidence',
  'contradiction',
  'unplaced',
  'unlabelled',
]

export const OUTCOMES = ['succeeded', 'failed', 'refused'] as const
export type Outcome = (typeof OUTCOMES)[number]

export const STARTED_BY: readonly StartedBy[] = ['person', 'automated', 'api']
export type Quality = 'any' | FacetFlag

export interface SaSearch {
  view?: Exclude<View, 'overview'>
  days?: 7 | 90
  range?: Exclude<TrendRange, '4w'>
  corpus?: Exclude<Corpus, 'all'>
  category?: string
  outcome?: Outcome
  sentiment?: string
  failure?: string
  signal?: MemorySignalKind
  memory?: 'reached'
  quality?: Quality
  check?: FacetFlag
  thread?: string
  source?: 'chat' | 'analyst'
  order?: Exclude<CategoryOrdering, 'total'>
  find?: string
  catfind?: string
  snapfind?: string
  q?: string
  theme?: string
  topic?: string
  page?: number
  node?: string
  since?: string
  until?: string
  started?: StartedBy
  person?: string
  agent?: string
  changes_q?: string
  ratings_q?: string
}

function text(raw: unknown): string | undefined {
  if (typeof raw !== 'string') return undefined
  const value = raw.trim()
  return value && value.length <= 512 ? value : undefined
}

export const Q_MAX_LENGTH = 200

function day(raw: unknown): string | undefined {
  return typeof raw === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(raw) ? raw : undefined
}

function pageOf(raw: unknown): number | undefined {
  const page = Number(raw)
  return Number.isSafeInteger(page) && page > 1 ? page : undefined
}

function oneOf<T extends string>(raw: unknown, choices: readonly T[]): T | undefined {
  return choices.find((choice) => choice === raw)
}

export function validateSearch(raw: Record<string, unknown>): SaSearch {
  const view = oneOf(raw.view, VIEWS)
  const days = oneOf(String(raw.days ?? ''), WINDOWS)
  const corpus = oneOf(raw.corpus, CORPORA)
  const quality = raw.quality === 'any' ? 'any' : oneOf(raw.quality, FLAGS)
  const thread = text(raw.thread)
  const range = oneOf(raw.range, TREND_RANGES)
  const search: SaSearch = {
    view: view === 'overview' ? undefined : view,
    days: days === '7' || days === '90' ? (Number(days) as 7 | 90) : undefined,
    corpus: corpus === 'all' ? undefined : corpus,
    range: range === '4w' ? undefined : range,
    category: text(raw.category),
    outcome: oneOf(raw.outcome, OUTCOMES),
    sentiment: text(raw.sentiment),
    failure: text(raw.failure),
    signal: oneOf(raw.signal, MEMORY_SIGNALS),
    memory: raw.memory === 'reached' ? 'reached' : undefined,
    quality,
    check: oneOf(raw.check, FLAGS),
    thread,
    source: thread ? oneOf(raw.source, ['chat', 'analyst'] as const) : undefined,
    order: oneOf(
      raw.order,
      CATEGORY_ORDERINGS.map((choice) => choice.value).filter((value) => value !== 'total'),
    ) as SaSearch['order'],
    find: text(raw.find),
    catfind: text(raw.catfind),
    snapfind: text(raw.snapfind),
    q: text(raw.q)?.slice(0, Q_MAX_LENGTH),
    theme: text(raw.theme),
    topic: text(raw.topic),
    page: pageOf(raw.page),
    node: text(raw.node),
    since: day(raw.since),
    until: day(raw.until),
    started: oneOf(raw.started, STARTED_BY),
    person: text(raw.person),
    agent: text(raw.agent),
    changes_q: text(raw.changes_q)?.slice(0, Q_MAX_LENGTH),
    ratings_q: text(raw.ratings_q)?.slice(0, Q_MAX_LENGTH),
  }
  if (thread && !search.view) search.view = 'conversations'
  return Object.fromEntries(
    Object.entries(search).filter(([, value]) => value !== undefined),
  ) as SaSearch
}

export interface Resolved {
  view: View
  days: number
  corpus: Corpus
  range: TrendRange
}

export function resolve(search: SaSearch): Resolved {
  return {
    view: search.view ?? 'overview',
    days: search.days ?? 30,
    corpus: search.corpus ?? 'all',
    range: search.range ?? '4w',
  }
}

export function pageOffset(search: SaSearch, limit: number): number {
  return ((search.page ?? 1) - 1) * limit
}

export function conversationQuery(
  search: SaSearch,
  offset: number,
  limit: number,
  hierarchy = false,
): FacetQuery {
  if (search.thread) {
    return { thread_id: search.thread, source: search.source, limit: 1, offset: 0 }
  }
  const { days, corpus } = resolve(search)
  return {
    days,
    source: corpus === 'all' ? undefined : corpus,
    category: search.category,
    theme: hierarchy ? search.theme : undefined,
    topic: hierarchy ? search.topic : undefined,
    q: hierarchy ? search.q : undefined,
    succeeded: search.outcome ? search.outcome === 'succeeded' : undefined,
    correct_refusal:
      search.outcome && search.outcome !== 'succeeded' ? search.outcome === 'refused' : undefined,
    sentiment: search.sentiment,
    failure_type: search.failure,
    signal: search.signal,
    memory_reached: search.memory === 'reached' || undefined,
    flag: search.quality,
    started_by: search.started,
    user_id: search.person,
    agent_id: search.agent,
    limit,
    offset,
  }
}

export function filterKey(search: SaSearch): string {
  return JSON.stringify([
    search.days,
    search.corpus,
    search.category,
    search.theme,
    search.topic,
    search.q,
    search.outcome,
    search.sentiment,
    search.failure,
    search.signal,
    search.memory,
    search.quality,
    search.thread,
    search.source,
    search.started,
    search.person,
    search.agent,
  ])
}

export function listKey(search: SaSearch): string {
  return JSON.stringify([search.view, filterKey(search), search.check])
}

export function hrefFor(search: SaSearch): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(search)) if (value) params.set(key, String(value))
  const query = params.toString()
  return query ? `/admin/session-analysis?${query}` : '/admin/session-analysis'
}

export const FILTER_KEYS = [
  'theme',
  'category',
  'topic',
  'outcome',
  'sentiment',
  'failure',
  'signal',
  'memory',
  'quality',
] as const

export type FilterKey = (typeof FILTER_KEYS)[number]

export function selectionOf(search: SaSearch, labels: Record<FilterKey, (v: string) => string>) {
  const selection: Record<string, string[]> = {}
  for (const key of FILTER_KEYS) {
    const value = search[key]
    if (value) selection[key] = [labels[key](value)]
  }
  return selection as FacetSelection
}
