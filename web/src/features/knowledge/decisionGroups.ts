import type {
  Facet,
  FacetSelection,
  IndexGrouping,
  IndexOrdering,
  StatusTone,
} from '../../patterns'
import { ORDER_LABELS } from '../../patterns/indexDisplay'
import type { AskIntent, AskVocabulary } from '../../patterns/askQuery'
import { requestPath, type DecisionRequest } from '../decisions/requests'
import { decisionPath, type Decision } from '../decisions/types'
import { pluralize } from '../../patterns/pluralize'

const AGREED = 'Agreed'
const IN_PROGRESS = 'In progress'
const HISTORY = 'History'
const WAITING = 'Waiting'

export const STATUS_GROUPING = 'status'
export const NEEDS_MY_ACTION = 'Needs you'
export const YOUR_REQUESTS = 'Your requests'
export const NO_AREA = 'Organization-wide'

const KIND_DECISION = 'Decision'
const KIND_REQUEST = 'Request'

const STATE_HINTS: Record<string, string> = {
  [NEEDS_MY_ACTION]: 'Waiting on you.',
  [YOUR_REQUESTS]: 'Requests you asked that are still open.',
  [AGREED]: 'Every agent follows these.',
  [IN_PROGRESS]: 'Waiting for confirmation or for a decision. Agents do not follow them yet.',
  [HISTORY]: 'Replaced, retired, rejected or answered.',
}

const groupKey = (label: string) => `${STATUS_GROUPING}:${label}`

export const DECISIONS_FOLDED_BY_DEFAULT: readonly string[] = [
  groupKey(IN_PROGRESS),
  groupKey(HISTORY),
]

export interface KnowledgeDecisionRow {
  key: string
  kind: 'decision' | 'request'
  kindLabel: string
  title: string
  summary: string
  href: string
  state: string
  mark: RowMark | null
  area: string | null
  decider: string | null
  who: string | null
  whoId: string | null
  excerpt: string
  when: string
  needsAction: boolean
  yours: boolean
  decision: Decision | null
  request: DecisionRequest | null
}

export const decisionKey = (id: string) => `decision:${id}`
export const requestKey = (id: string) => `request:${id}`

export function decisionStateOf(row: Pick<Decision, 'binding' | 'status'>): string {
  if (row.binding) return AGREED
  if (row.status === 'pending') return IN_PROGRESS
  return HISTORY
}

export function requestStateOf(row: Pick<DecisionRequest, 'status'>): string {
  return row.status === 'draft' || row.status === 'open' ? IN_PROGRESS : HISTORY
}

const oneLine = (text: string) => text.replace(/\s+/g, ' ').trim()

export const askedBy = (votes: number) => `${pluralize(votes, 'person', 'people')} asked`

export interface RowMark {
  tone: StatusTone
  label: string
}

const WAITING_ON_YOU = 'Waiting on you'

const joinOr = (names: readonly string[]) => names.join(' or ')

export function decisionNeedsYou(row: Decision, viewerId: string | null): boolean {
  return (
    row.status === 'pending' &&
    row.can_confirm &&
    viewerId !== null &&
    row.decided_by_user_id === viewerId
  )
}

export function requestNeedsYou(row: DecisionRequest, viewerId: string | null): boolean {
  if (row.status === 'draft') return row.can_confirm
  if (row.status !== 'open' || row.pending_decision_id || viewerId === null) return false
  return (
    (row.decider_ids ?? []).includes(viewerId) || (row.unowned === true && row.can_decide === true)
  )
}

export function decisionMark(row: Decision, long = false, viewerId: string | null = null): RowMark {
  if (row.binding) return { tone: 'ready', label: AGREED }
  switch (row.status) {
    case 'pending':
      if (decisionNeedsYou(row, viewerId)) {
        return { tone: 'needs-you', label: long ? `${WAITING_ON_YOU} to confirm` : WAITING_ON_YOU }
      }
      return {
        tone: 'waiting',
        label:
          long && row.decided_by_name ? `Waiting on ${row.decided_by_name} to confirm` : WAITING,
      }
    case 'superseded':
      return { tone: 'stopped', label: 'Replaced' }
    case 'retired':
      return { tone: 'stopped', label: 'Retired' }
    case 'rejected':
      return {
        tone: 'stopped',
        label: row.rejected_by && row.rejected_by === row.recorded_by ? 'Withdrawn' : 'Rejected',
      }
    default:
      return { tone: 'stopped', label: row.status }
  }
}

export function requestMark(
  row: DecisionRequest,
  long = false,
  viewerId: string | null = null,
): RowMark {
  switch (row.status) {
    case 'draft':
      return row.can_confirm
        ? { tone: 'needs-you', label: WAITING_ON_YOU }
        : { tone: 'draft', label: 'Draft' }
    case 'open': {
      if (requestNeedsYou(row, viewerId)) {
        return { tone: 'needs-you', label: long ? `${WAITING_ON_YOU} to decide` : WAITING_ON_YOU }
      }
      if (!long) return { tone: 'waiting', label: WAITING }
      if (row.pending_decision_id) {
        return { tone: 'waiting', label: 'Waiting for its decider to confirm' }
      }
      if (row.unowned) return { tone: 'waiting', label: 'Waiting for an admin to decide' }
      if (row.decider_names.length > 0 && row.decider_names.length <= 2) {
        return { tone: 'waiting', label: `Waiting on ${joinOr(row.decider_names)} to decide` }
      }
      return {
        tone: 'waiting',
        label: row.domain_name
          ? `Waiting for the ${row.domain_name} deciders`
          : 'Waiting for its deciders',
      }
    }
    case 'decided':
      return { tone: 'ready', label: 'Decided' }
    case 'declined':
      return { tone: 'stopped', label: 'Declined' }
    case 'withdrawn':
      return { tone: 'stopped', label: 'Withdrawn' }
    default:
      return { tone: 'stopped', label: row.status }
  }
}

export function fromDecision(row: Decision, viewerId: string | null = null): KnowledgeDecisionRow {
  const state = decisionStateOf(row)
  return {
    key: decisionKey(row.id),
    kind: 'decision',
    kindLabel: KIND_DECISION,
    title: row.title,
    summary: row.statement,
    href: decisionPath(row.id),
    state,
    mark: decisionMark(row, true, viewerId),
    yours: false,
    area: row.domain_name ?? null,
    decider: row.decided_by_name || null,
    who: row.decided_by_name || null,
    whoId: row.decided_by_user_id ?? null,
    excerpt: oneLine(row.statement),
    when: row.decided_at,
    needsAction: decisionNeedsYou(row, viewerId),
    decision: row,
    request: null,
  }
}

export function fromRequest(
  row: DecisionRequest,
  viewerId: string | null = null,
): KnowledgeDecisionRow {
  const state = requestStateOf(row)
  const draft = row.status === 'draft'
  return {
    key: requestKey(row.id),
    kind: 'request',
    kindLabel: KIND_REQUEST,
    title: row.question,
    summary: draft ? 'Draft, only you can see it' : askedBy(row.votes),
    href: requestPath(row.id),
    state,
    mark: requestMark(row, true, viewerId),
    yours:
      viewerId !== null &&
      row.requested_by === viewerId &&
      (row.status === 'open' || row.status === 'draft') &&
      !requestNeedsYou(row, viewerId),
    area: row.domain_name ?? null,
    decider: null,
    who: row.requested_by_name ?? null,
    whoId: row.requested_by ?? null,
    excerpt: oneLine(row.context ?? ''),
    when: row.decided_at ?? row.requested_at,
    needsAction: requestNeedsYou(row, viewerId) && row.status === 'open',
    decision: null,
    request: row,
  }
}

export const metaLine = (row: KnowledgeDecisionRow) =>
  [row.area, row.summary].filter(Boolean).join(' · ')

export const showRowStatus = (row: KnowledgeDecisionRow, groupedByStatus: boolean) =>
  row.mark !== null && (!groupedByStatus || row.mark.tone === 'needs-you' || row.state === HISTORY)

const areaOf = (row: KnowledgeDecisionRow) => row.area ?? NO_AREA

export const DECISION_GROUPINGS: readonly IndexGrouping<KnowledgeDecisionRow>[] = [
  {
    id: STATUS_GROUPING,
    label: 'Status',
    groupOf: (row) => (row.needsAction ? NEEDS_MY_ACTION : row.yours ? YOUR_REQUESTS : row.state),
    order: [NEEDS_MY_ACTION, YOUR_REQUESTS, AGREED, IN_PROGRESS, HISTORY],
    head: (label) => ({ hint: STATE_HINTS[label] }),
  },
  { id: 'area', label: 'Domain', groupOf: areaOf },
  { id: 'decider', label: 'Decided by', groupOf: (row) => row.decider ?? 'Not decided yet' },
  { id: 'none', label: 'No grouping' },
]

export const DECISION_ORDERINGS: readonly IndexOrdering<KnowledgeDecisionRow>[] = [
  {
    id: 'name',
    label: ORDER_LABELS.name,
    compare: (a, b) => a.title.localeCompare(b.title, undefined, { sensitivity: 'base' }),
  },
  {
    id: 'recent',
    label: 'Decided',
    compare: (a, b) => b.when.localeCompare(a.when),
  },
]

export const DECISION_FACETS: readonly Facet<KnowledgeDecisionRow>[] = [
  {
    key: 'status',
    label: 'Status',
    values: (row) => [row.state],
    order: [AGREED, IN_PROGRESS, HISTORY],
  },
  { key: 'area', label: 'Domain', values: (row) => [areaOf(row)] },
  {
    key: 'decider',
    label: 'Decided by',
    values: (row) => (row.decider ? [row.decider] : []),
  },
  {
    key: 'kind',
    label: 'Kind',
    values: (row) => [row.kindLabel],
    order: [KIND_DECISION, KIND_REQUEST],
  },
]

export function decisionFacets(
  rows: readonly KnowledgeDecisionRow[],
): Facet<KnowledgeDecisionRow>[] {
  if (!rows.some((row) => row.needsAction)) return [...DECISION_FACETS]
  return [
    {
      key: 'action',
      label: NEEDS_MY_ACTION,
      values: (row) => (row.needsAction ? [NEEDS_MY_ACTION] : []),
      options: [NEEDS_MY_ACTION],
      toggle: true,
    },
    ...DECISION_FACETS,
  ]
}

export function foldedFor(
  rows: readonly Pick<KnowledgeDecisionRow, 'state'>[],
  folded: ReadonlySet<string>,
): ReadonlySet<string> {
  const present = new Set(rows.map((row) => row.state))
  if (present.size === 0 || present.has(AGREED)) return folded
  const first = [IN_PROGRESS, HISTORY].find((label) => present.has(label))!
  if (!folded.has(groupKey(first))) return folded
  const next = new Set(folded)
  next.delete(groupKey(first))
  return next
}

export const DECISION_ASK_PLACEHOLDER = 'Search or ask'

const DECISION_STATE_WORDS: Record<string, string> = {
  agreed: AGREED,
  binding: AGREED,
  active: AGREED,
  waiting: IN_PROGRESS,
  pending: IN_PROGRESS,
  'in progress': IN_PROGRESS,
  history: HISTORY,
  retired: HISTORY,
  superseded: HISTORY,
  rejected: HISTORY,
}

export function decisionAskVocabulary(rows: readonly KnowledgeDecisionRow[]): AskVocabulary {
  const deciders = [...new Set(rows.flatMap((row) => (row.decider ? [row.decider] : [])))]
  return {
    kinds: DECISION_STATE_WORDS,
    people: deciders.map((id) => ({ id, name: id })),
    labels: { kind: 'Status', person: 'Decided by', text: 'Search' },
  }
}

export function decisionAskSelection(intent: AskIntent): FacetSelection {
  const next: Record<string, readonly string[]> = {}
  if (intent.kinds.length > 0) next.status = [...new Set(intent.kinds)]
  if (intent.people.length > 0) next.decider = intent.people
  return next
}
