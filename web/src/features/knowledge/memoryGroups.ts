import { autopilotOn } from '../improvement/autopilot'
import type { ReactNode } from 'react'
import type {
  Facet,
  FacetSelection,
  IndexGrouping,
  IndexOrdering,
  StatusTone,
} from '../../patterns'
import { ORDER_LABELS } from '../../patterns/indexDisplay'
import type { AskIntent, AskVocabulary } from '../../patterns/askQuery'
import type { KnowledgeMemoryItem } from './memory'

export const IN_USE = 'In use'
export const HISTORY = 'History'
export const STATUS_GROUPING = 'status'
export const AREA_GROUPING = 'area'
export const NEEDS_MY_ACTION = 'Needs you'
export const CONFLICTS = 'Conflicts'
export const NOT_CHECKED = 'Not reviewed'
export const NO_AREA = 'No domain'

export const CONFLICT = 'Conflict'
export const OUT_OF_DATE = 'Out of date'
export const CHECKED = 'Checked'
export const VERIFIED = 'Verified'
export const APPLIED_WITHOUT_CHECKS = 'Applied without checks'
export const COULD_NOT_CHECK = "Couldn't check"
export const WAITING_ON_YOU = 'Waiting on you'

const STATE_HINTS: Record<string, string> = {
  [NEEDS_MY_ACTION]: 'Waiting on you.',
  [CONFLICTS]: 'Two items disagree.',
  [IN_USE]: 'Agents use these when they answer.',
  [OUT_OF_DATE]: 'A decision replaced these. Agents follow the decision.',
  [HISTORY]: 'Retired, or dismissed by you. Agents do not use them for you.',
}

export const MEMORY_FOLDED_BY_DEFAULT: readonly string[] = [`${STATUS_GROUPING}:${HISTORY}`]

export interface KnowledgeMemoryRow {
  key: string
  title: string
  statement: string
  area: string | null
  areas: string[]
  state: string
  mark: { tone: StatusTone; label: string }
  when: string
  needsAction: boolean
  searchText: string[]
  item: KnowledgeMemoryItem
}

export function memoryStateOf(item: Pick<KnowledgeMemoryItem, 'state' | 'dismissed'>): string {
  return item.state === 'retired' || item.dismissed ? HISTORY : IN_USE
}

export interface MemoryWords {
  checks?: boolean
}

export function memoryMark(
  item: KnowledgeMemoryItem,
  words: MemoryWords = {},
): { tone: StatusTone; label: string } | null {
  if (item.state === 'retired' || item.dismissed) return null
  if (item.disputed) return { tone: 'failed', label: CONFLICT }
  if (item.settled_by && item.settled_by.status !== 'pending')
    return { tone: 'needs-you', label: OUT_OF_DATE }
  if (item.verification === 'failing') return { tone: 'needs-you', label: OUT_OF_DATE }
  if (item.verification === 'verified' && !autopilotOn())
    return { tone: 'nothing-new', label: words.checks ? VERIFIED : CHECKED }
  return null
}

function rowMark(
  item: KnowledgeMemoryItem,
  words: MemoryWords,
): NonNullable<KnowledgeMemoryRow['mark']> {
  if (item.state === 'retired') return { tone: 'stopped', label: 'Retired' }
  if (item.dismissed) return { tone: 'stopped', label: 'Dismissed' }
  const mark = memoryMark(item, words)
  if (mark?.label === CONFLICT) return mark
  if (item.needs_action) return { tone: 'needs-you', label: WAITING_ON_YOU }
  if (mark) return mark
  if (autopilotOn()) return { tone: 'nothing-new', label: IN_USE }
  if (words.checks && item.check_blocked) return { tone: 'draft', label: COULD_NOT_CHECK }
  return { tone: 'draft', label: words.checks ? APPLIED_WITHOUT_CHECKS : NOT_CHECKED }
}

export function fromMemoryItem(
  item: KnowledgeMemoryItem,
  words: MemoryWords = {},
): KnowledgeMemoryRow {
  return {
    key: item.id,
    title: item.title || 'Untitled',
    statement: item.statement,
    area: item.domain_names[0] ?? null,
    areas: item.domain_names,
    state: memoryStateOf(item),
    mark: rowMark(item, words),
    when: item.updated_at ?? '',
    needsAction: item.needs_action,
    searchText: [item.title, item.statement, ...item.domain_names],
    item,
  }
}

const oneLine = (text: string) => text.replace(/\s+/g, ' ').trim()

export function conflictLead(item: KnowledgeMemoryItem): string {
  const titles = item.conflicts_with.map((side) => `“${side.title || 'Untitled'}”`)
  if (titles.length === 0) return 'Conflicts with a newer statement'
  return `Conflicts with ${titles.length > 2 ? `${titles[0]} and ${titles.length - 1} more` : titles.join(' and ')}`
}

export function metaLine(row: KnowledgeMemoryRow): string {
  if (row.mark.label === CONFLICT && !row.item.dismissed && row.item.state !== 'retired') {
    return conflictLead(row.item)
  }
  return oneLine(row.statement)
}

const areaOf = (row: KnowledgeMemoryRow) => row.area ?? NO_AREA

export const memoryGroupings = (
  areaEnd: (area: string) => ReactNode,
): readonly IndexGrouping<KnowledgeMemoryRow>[] => [
  {
    id: STATUS_GROUPING,
    label: 'Status',
    groupOf: (row) =>
      row.state === HISTORY
        ? HISTORY
        : row.needsAction
          ? NEEDS_MY_ACTION
          : row.mark.label === CONFLICT
            ? CONFLICTS
            : row.mark.label === OUT_OF_DATE
              ? OUT_OF_DATE
              : IN_USE,
    order: [NEEDS_MY_ACTION, CONFLICTS, OUT_OF_DATE, IN_USE, HISTORY],
    head: (label) => ({ hint: STATE_HINTS[label] }),
  },
  {
    id: AREA_GROUPING,
    label: 'Domain',
    groupOf: areaOf,
    head: (label) => ({ end: areaEnd(label) }),
  },
  { id: 'none', label: 'No grouping' },
]

export const MEMORY_ORDERINGS: readonly IndexOrdering<KnowledgeMemoryRow>[] = [
  {
    id: 'name',
    label: ORDER_LABELS.name,
    compare: (a, b) => a.title.localeCompare(b.title, undefined, { sensitivity: 'base' }),
  },
  {
    id: 'recent',
    label: ORDER_LABELS.edited,
    compare: (a, b) => b.when.localeCompare(a.when),
  },
]

const MARKS = [
  CONFLICT,
  WAITING_ON_YOU,
  OUT_OF_DATE,
  CHECKED,
  VERIFIED,
  NOT_CHECKED,
  APPLIED_WITHOUT_CHECKS,
  COULD_NOT_CHECK,
  'Retired',
  'Dismissed',
]

export const APPLIES_TO = 'Applies to'
export const REACHES = 'Reaches'
export const reachesWord = (checks: boolean) => (checks ? REACHES : APPLIES_TO)

const MEMORY_FACETS: readonly Facet<KnowledgeMemoryRow>[] = [
  { key: 'status', label: 'Status', values: (row) => [row.state], order: [IN_USE, HISTORY] },
  {
    key: 'area',
    label: 'Domain',
    values: (row) => (row.areas.length > 0 ? row.areas : [NO_AREA]),
  },
  {
    key: 'applies',
    label: APPLIES_TO,
    values: (row) => [layerOf(row.item)],
    order: ['Company'],
  },
  {
    key: 'mark',
    label: 'Mark',
    values: (row) => [row.mark.label],
    order: MARKS,
  },
]

export function memoryFacets(
  rows: readonly KnowledgeMemoryRow[],
  words: MemoryWords = {},
): Facet<KnowledgeMemoryRow>[] {
  const facets = words.checks
    ? MEMORY_FACETS.map((f) => (f.key === 'applies' ? { ...f, label: REACHES } : f))
    : MEMORY_FACETS
  if (!rows.some((row) => row.needsAction)) return [...facets]
  return [
    {
      key: 'action',
      label: NEEDS_MY_ACTION,
      values: (row) => (row.needsAction ? [NEEDS_MY_ACTION] : []),
      options: [NEEDS_MY_ACTION],
      toggle: true,
    },
    ...facets,
  ]
}

export function foldedFor(
  rows: readonly Pick<KnowledgeMemoryRow, 'state'>[],
  folded: ReadonlySet<string>,
): ReadonlySet<string> {
  const key = `${STATUS_GROUPING}:${HISTORY}`
  if (rows.length === 0 || rows.some((row) => row.state === IN_USE) || !folded.has(key)) {
    return folded
  }
  const next = new Set(folded)
  next.delete(key)
  return next
}

export const MEMORY_ASK_PLACEHOLDER = 'Search or ask'

const MEMORY_ASK_WORDS: Record<string, string> = {
  conflict: CONFLICT,
  conflicts: CONFLICT,
  disputed: CONFLICT,
  contradicting: CONFLICT,
  'out of date': OUT_OF_DATE,
  outdated: OUT_OF_DATE,
  failing: OUT_OF_DATE,
  checked: CHECKED,
  verified: CHECKED,
  'in use': IN_USE,
  active: IN_USE,
  history: HISTORY,
  retired: HISTORY,
  dismissed: HISTORY,
}

export function memoryAskVocabulary(words: MemoryWords = {}): AskVocabulary {
  return {
    kinds: words.checks
      ? { ...MEMORY_ASK_WORDS, checked: VERIFIED, verified: VERIFIED }
      : MEMORY_ASK_WORDS,
    people: [],
    labels: { kind: 'Status', text: 'Search' },
  }
}

export function memoryAskSelection(intent: AskIntent): FacetSelection {
  const next: Record<string, readonly string[]> = {}
  const unique = [...new Set(intent.kinds)]
  const states = unique.filter((kind) => kind === IN_USE || kind === HISTORY)
  const marks = unique.filter((kind) => MARKS.includes(kind))
  if (states.length > 0) next.status = states
  if (marks.length > 0) next.mark = marks
  return next
}

export function areaHref(row: KnowledgeMemoryRow, isAdmin: boolean): string | null {
  const slug = row.item.domain_slugs[0]
  return slug && (isAdmin || row.item.reaches_me) ? `/memory/d/${encodeURIComponent(slug)}` : null
}

export function appliesDetail(item: Pick<KnowledgeMemoryItem, 'scope' | 'applies_to'>): string {
  const who = layerOf(item)
  if (item.scope === 'all') return 'Everyone. Agents use it in every answer.'
  if (item.scope.startsWith('group:')) return `${who}. Agents use it only for people in this group.`
  return `${who}. Agents use it only for this person.`
}

export function layerOf(item: Pick<KnowledgeMemoryItem, 'scope' | 'applies_to'>): string {
  return item.applies_to || (item.scope === 'all' ? 'Company' : 'A group')
}
