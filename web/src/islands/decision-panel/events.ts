export const OPEN = 'agnes:decision-open'
export const RESOLVED = 'agnes:decision-resolved'
export const REOPEN = 'agnes:decision-reopen'
export const CLEAR = 'agnes:decision-clear'
export const ANSWER = 'agnes:decision-answer'
export const SESSION_OPEN = 'agnes:session-open'

export type QuestionOptionSpec = { label: string; description?: string; preview?: string }

export type QuestionSpec = {
  question: string
  header?: string
  multiSelect: boolean
  options: QuestionOptionSpec[]
}

export type OpenDetail = {
  requestId: string
  brand: string
  questions: [QuestionSpec, ...QuestionSpec[]]
  recordSlot: HTMLElement
}

export type Decision = 'answered' | 'dismissed' | 'timeout' | 'cancelled' | 'unattended'

export type ResolvedDetail = {
  requestId: string
  decision: Decision
  answers: Record<string, string>
}

export type AnswerDetail =
  { requestId: string; answers: Record<string, string> } | { requestId: string; dismissed: true }

const DECISIONS: readonly Decision[] = [
  'answered',
  'dismissed',
  'timeout',
  'cancelled',
  'unattended',
]

function record(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null ? (value as Record<string, unknown>) : null
}

function asOption(value: unknown): QuestionOptionSpec | null {
  const o = record(value)
  if (!o || typeof o.label !== 'string' || o.label === '') return null
  return {
    label: o.label,
    description: typeof o.description === 'string' && o.description ? o.description : undefined,
    preview: typeof o.preview === 'string' && o.preview ? o.preview : undefined,
  }
}

function asQuestion(value: unknown): QuestionSpec | null {
  const q = record(value)
  if (!q || typeof q.question !== 'string' || q.question === '') return null
  const options = Array.isArray(q.options)
    ? q.options.map(asOption).filter((o): o is QuestionOptionSpec => o !== null)
    : []
  return {
    question: q.question,
    header: typeof q.header === 'string' && q.header ? q.header : undefined,
    multiSelect: q.multiSelect === true,
    options,
  }
}

export function asOpen(detail: unknown): OpenDetail | null {
  const d = record(detail)
  if (!d || typeof d.requestId !== 'string' || !(d.recordSlot instanceof HTMLElement)) return null
  const questions = Array.isArray(d.questions)
    ? d.questions.map(asQuestion).filter((q): q is QuestionSpec => q !== null)
    : []
  const [first, ...rest] = questions
  if (!first) return null
  return {
    requestId: d.requestId,
    brand: typeof d.brand === 'string' && d.brand ? d.brand : 'Agnes',
    questions: [first, ...rest],
    recordSlot: d.recordSlot,
  }
}

export function asResolved(detail: unknown): ResolvedDetail | null {
  const d = record(detail)
  if (!d || typeof d.requestId !== 'string') return null
  const decision = DECISIONS.find((x) => x === d.decision) ?? 'dismissed'
  const answers: Record<string, string> = {}
  const raw = record(d.answers)
  if (decision === 'answered' && raw) {
    for (const [k, v] of Object.entries(raw)) if (typeof v === 'string') answers[k] = v
  }
  return { requestId: d.requestId, decision, answers }
}

export function requestIdOf(detail: unknown): string | null {
  const d = record(detail)
  return d && typeof d.requestId === 'string' ? d.requestId : null
}
