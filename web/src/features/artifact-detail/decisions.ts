import { shortDate, toDate } from '../../patterns/moment'
import { originallyLabel } from './comments'
import type { Decision, DecisionCreate, DecisionDraft, DecisionUpdate, Outcome } from './api'

export const DECISION_TITLE_MAX = 200
export const DECISION_TEXT_MAX = 20000

export const OUTCOMES: { value: Outcome; label: string }[] = [
  { value: 'accepted', label: 'Accepted' },
  { value: 'rejected', label: 'Rejected' },
  { value: 'deferred', label: 'Deferred' },
]

export const isOutcome = (value: string): value is Outcome =>
  OUTCOMES.some((o) => o.value === value)

export const OUTCOME_COLOR: Record<Outcome, 'green-inverse' | 'orange-inverse' | 'amber-inverse'> =
  {
    accepted: 'green-inverse',
    rejected: 'orange-inverse',
    deferred: 'amber-inverse',
  }

export interface DecisionForm {
  id: string | null
  title: string
  outcome: Outcome
  decidedBy: string
  decidedOn: string
  originalDecidedOn: string
  version: string
  statement: string
  rationale: string
  supersedes: string
  sources: string[]
}

export const NONE = '__none__'

export const emptyForm = (): DecisionForm => ({
  id: null,
  title: '',
  outcome: 'accepted',
  decidedBy: '',
  decidedOn: '',
  originalDecidedOn: '',
  version: NONE,
  statement: '',
  rationale: '',
  supersedes: NONE,
  sources: [],
})

export const formFromDecision = (decision: Decision): DecisionForm => {
  const day = decision.decided_at.slice(0, 10)
  return {
    id: decision.id,
    title: decision.title,
    outcome: decision.outcome,
    decidedBy: decision.decided_by_name ?? '',
    decidedOn: day,
    originalDecidedOn: day,
    version: decision.version_number ? String(decision.version_number) : NONE,
    statement: decision.statement,
    rationale: decision.rationale,
    supersedes: decision.supersedes_id ?? NONE,
    sources: decision.source_threads
      .filter((s) => s.available && s.id)
      .flatMap((s) => (s.id ? [s.id] : [])),
  }
}

export const formFromDraft = (draft: DecisionDraft, version: number): DecisionForm => ({
  ...emptyForm(),
  title: draft.title,
  outcome: draft.outcome,
  statement: draft.statement,
  rationale: draft.rationale,
  version: String(version),
  sources: draft.source_thread_ids,
})

const optional = (value: string) => (value === NONE || value === '' ? null : value)

export const createBody = (form: DecisionForm): DecisionCreate => ({
  title: form.title.trim(),
  outcome: form.outcome,
  statement: form.statement,
  rationale: form.rationale,
  source_thread_ids: form.sources,
  ...(form.decidedBy.trim() ? { decided_by_name: form.decidedBy.trim() } : {}),
  ...(form.decidedOn ? { decided_at: form.decidedOn } : {}),
  ...(optional(form.version) ? { version_number: Number(form.version) } : {}),
  ...(optional(form.supersedes) ? { supersedes_id: optional(form.supersedes) } : {}),
})

export const updateBody = (form: DecisionForm): DecisionUpdate => ({
  title: form.title.trim(),
  outcome: form.outcome,
  statement: form.statement,
  rationale: form.rationale,
  source_thread_ids: form.sources,
  decided_by_name: form.decidedBy.trim() || null,
  version_number: optional(form.version) ? Number(form.version) : null,
  supersedes_id: optional(form.supersedes),
  ...(form.decidedOn && form.decidedOn !== form.originalDecidedOn
    ? { decided_at: form.decidedOn }
    : {}),
})

export const replaceable = (decisions: Decision[], form: DecisionForm) =>
  decisions.filter(
    (d) =>
      d.id !== form.id && ((d.outcome === 'accepted' && !d.superseded) || d.id === form.supersedes),
  )

const day = (value: string) => {
  const at = toDate(value)
  return at ? shortDate(at) : ''
}

export const decisionMeta = (decision: Decision) => {
  const imported = Boolean(
    decision.imported_author_name ||
    decision.imported_created_at ||
    decision.imported_recorder_name,
  )
  return [
    decision.decided_by_name,
    day(decision.decided_at),
    originallyLabel(decision),
    decision.imported_recorder_name?.trim()
      ? `Originally recorded by ${decision.imported_recorder_name.trim()}`
      : '',
    imported && decision.recorded_by_name?.trim()
      ? `Recorded by ${decision.recorded_by_name.trim()}`
      : '',
  ]
    .filter(Boolean)
    .join(' · ')
}
