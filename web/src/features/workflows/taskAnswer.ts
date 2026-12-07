import { formatNumber } from '../../patterns/numberFormat'

export type TaskFieldKind = 'text' | 'choice' | 'number' | 'integer' | 'boolean' | 'json'

export interface TaskField {
  name: string
  label: string
  hint: string | undefined
  kind: TaskFieldKind
  required: boolean
  choices: string[]
}

export type TaskValue = string | boolean

type JsonSchema = {
  title?: string
  description?: string
  type?: string
  enum?: unknown[]
  properties?: Record<string, JsonSchema>
  required?: string[]
}

export function humanise(name: string): string {
  const words = name
    .replace(/[_-]+/g, ' ')
    .replace(/([a-z])([A-Z])/g, '$1 $2')
    .trim()
  return words ? words.charAt(0).toUpperCase() + words.slice(1).toLowerCase() : name
}

export function taskFields(schema: Record<string, unknown>): TaskField[] {
  const typed = schema as JsonSchema
  const required = new Set(typed.required ?? [])
  return Object.entries(typed.properties ?? {}).map(([name, field]) => {
    const choices = Array.isArray(field.enum) ? field.enum.map(String) : []
    let kind: TaskFieldKind = 'json'
    if (choices.length > 0) kind = 'choice'
    else if (field.type === 'string') kind = 'text'
    else if (field.type === 'number') kind = 'number'
    else if (field.type === 'integer') kind = 'integer'
    else if (field.type === 'boolean') kind = 'boolean'
    const hint =
      field.description ??
      (kind === 'json' ? 'Enter this as JSON, for example {"a": 1} or ["x", "y"].' : undefined)
    return {
      name,
      label: field.title ?? humanise(name),
      hint,
      kind,
      required: required.has(name),
      choices,
    }
  })
}

export function initialValues(fields: TaskField[]): Record<string, TaskValue> {
  return Object.fromEntries(
    fields.map((f) => [f.name, f.kind === 'boolean' && f.required ? false : '']),
  )
}

export type BuiltAnswer = { answer: Record<string, unknown> } | { problem: string; field: string }

export function missingText(field: TaskField): string {
  return field.kind === 'choice' || field.kind === 'boolean'
    ? 'Choose an answer first.'
    : 'Write an answer first.'
}

export function firstMissing(
  fields: TaskField[],
  values: Record<string, TaskValue>,
): TaskField | undefined {
  return fields.find((field) => {
    if (!field.required || (field.kind === 'boolean' && field.required)) return false
    const raw = values[field.name]
    return typeof raw !== 'string' || raw.trim() === ''
  })
}

export function buildAnswer(fields: TaskField[], values: Record<string, TaskValue>): BuiltAnswer {
  const answer: Record<string, unknown> = {}
  for (const field of fields) {
    const raw = values[field.name]
    if (field.kind === 'boolean' && field.required) {
      answer[field.name] = raw === true
      continue
    }
    const text = typeof raw === 'string' ? raw.trim() : ''
    if (text === '') {
      if (field.required) return { problem: missingText(field), field: field.name }
      continue
    }
    if (field.kind === 'boolean') {
      answer[field.name] = text === 'yes'
    } else if (field.kind === 'text' || field.kind === 'choice') {
      answer[field.name] = typeof raw === 'string' ? raw : text
    } else if (field.kind === 'number' || field.kind === 'integer') {
      const parsed = Number(text)
      if (!Number.isFinite(parsed) || (field.kind === 'integer' && !Number.isInteger(parsed))) {
        return {
          problem: `${field.label} must be ${field.kind === 'integer' ? 'a whole number' : 'a number'}.`,
          field: field.name,
        }
      }
      answer[field.name] = parsed
    } else {
      try {
        answer[field.name] = JSON.parse(text)
      } catch {
        return {
          problem: `Enter ${field.label} as JSON.`,
          field: field.name,
        }
      }
    }
  }
  return { answer }
}

export interface TaskDecision {
  field: string
  kind: 'boolean' | 'choice' | 'named'
  words?: 'approve' | 'ok'
  choices: readonly string[]
  note: string | undefined
  noteRequired: boolean
  noteLabel?: string
}

export const MAX_CHOICE_BUTTONS = 5

const DECISION_WORDS = new Set(['approve', 'approval', 'approved', 'ok', 'okay'])

function decides(field: TaskField): boolean {
  if (field.kind === 'boolean') return true
  return (
    field.kind === 'choice' &&
    field.required &&
    field.choices.length >= 2 &&
    field.choices.length <= MAX_CHOICE_BUTTONS
  )
}

function stepWords(step: string | undefined): string[] {
  return (step ?? '')
    .replace(/([a-z])([A-Z])/g, '$1 $2')
    .toLowerCase()
    .split(/[^a-z0-9]+/)
}

export function namesADecision(step: string | undefined): boolean {
  return stepWords(step).some((word) => DECISION_WORDS.has(word))
}

function decisionWords(step: string | undefined): 'approve' | 'ok' {
  const words = stepWords(step)
  return words.some((word) => ['approve', 'approval', 'approved'].includes(word)) ? 'approve' : 'ok'
}

export function decisionOf(fields: TaskField[], step?: string): TaskDecision | undefined {
  const deciding = fields.filter(decides)
  const flag = deciding.length === 1 ? deciding[0] : undefined
  if (!flag) {
    const only = fields.length === 1 ? fields[0] : undefined
    return only && only.name === 'answer' && only.kind === 'text' && namesADecision(step)
      ? {
          field: only.name,
          kind: 'named',
          words: decisionWords(step),
          choices: [],
          note: undefined,
          noteRequired: false,
        }
      : undefined
  }
  if (fields.length > 2) return undefined
  const kind = flag.kind === 'boolean' ? 'boolean' : 'choice'
  const note = fields.find((field) => field !== flag)
  if (!note) {
    return { field: flag.name, kind, choices: flag.choices, note: undefined, noteRequired: false }
  }
  return note.kind === 'text' && (!note.required || flag.required)
    ? {
        field: flag.name,
        kind,
        choices: flag.choices,
        note: note.name,
        noteRequired: note.required,
        noteLabel: note.label,
      }
    : undefined
}

export function takesNote(decision: TaskDecision): boolean {
  return decision.kind === 'named' || decision.note !== undefined
}

export function decisionAnswer(
  decision: TaskDecision,
  value: boolean | string,
  note: string,
): Record<string, unknown> {
  const text = note.trim()
  if (decision.kind === 'named') {
    const word = value === true ? 'Approved' : 'Rejected'
    return { [decision.field]: text ? `${word}: ${text}` : word }
  }
  return decision.note && text
    ? { [decision.field]: value, [decision.note]: decision.noteRequired ? note : text }
    : { [decision.field]: value }
}

export function choiceLabel(choice: string): string {
  const text = choice.replace(/[_-]+/g, ' ').trim()
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : choice
}

export function choiceLabels(choices: readonly string[]): string[] {
  const labels = choices.map(choiceLabel)
  return new Set(labels).size === labels.length ? labels : [...choices]
}

function count(text: string, mark: string): number {
  return text.split(mark).length - 1
}

function splitsLink(line: string, next: string): boolean {
  return (
    /\]\(\s*$/.test(line) ||
    /^\s*\)/.test(next) ||
    (count(line, '[') > count(line, ']') && /\]\(/.test(next))
  )
}

const BLOCK_START = /^(\s*([-*+]\s|\d+[.)]\s|[|>#]|```|~~~|\[[^\]]+\]:)| {4}|\t)/

const FENCE = /^[ \t>]*(?:`{3}|~{3})/m

export function withLineBreaks(source: string): string {
  if (FENCE.test(source)) return source
  const lines = source.replace(/\r\n?/g, '\n').split('\n')
  return lines
    .map((line, index) => {
      const next = lines[index + 1]
      if (
        next === undefined ||
        line.trim() === '' ||
        next.trim() === '' ||
        BLOCK_START.test(line) ||
        BLOCK_START.test(next) ||
        splitsLink(line, next) ||
        line.endsWith('  ') ||
        line.endsWith('\\')
      )
        return line
      return `${line}\\`
    })
    .join('\n')
}

export type TaskPart = { text: string } | { label: string; value: string }

const LEAD_SENTENCE = /^(.*[.!?])\s+([^.!?]*\S)\s*$/

export function taskPartsOf(parts: unknown): TaskPart[] | null {
  if (!Array.isArray(parts) || parts.length === 0) return null
  const out: TaskPart[] = []
  for (const part of parts) {
    if (part === null || typeof part !== 'object') return null
    const item = part as { text?: unknown; label?: unknown; value?: unknown }
    if (typeof item.label === 'string' && typeof item.value === 'string') {
      const lead = LEAD_SENTENCE.exec(item.label)
      if (lead?.[1] && lead[2]) out.push({ text: lead[1] }, { label: lead[2], value: item.value })
      else out.push({ label: item.label, value: item.value })
    } else if (typeof item.text === 'string') {
      out.push({ text: item.text })
    } else {
      return null
    }
  }
  return out
}

export interface AnswerRow {
  label: string
  value: string
  kind: 'text' | 'markdown' | 'json'
}

const MAX_ANSWER_ROWS = 20

function scalarText(value: string | number | boolean | null): string {
  if (value === null) return '—'
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  return typeof value === 'number' ? formatNumber(value) : value
}

const MACHINE_REF = /^[\w-]{12,}:\d+$/

export interface PersonAnswer {
  verdict: string
  note: string | null
}

const VERDICT_WORDS: Record<string, string> = {
  ok: 'OK',
  okay: 'OK',
  not_ok: 'Not OK',
  approve: 'Approve',
  approved: 'Approved',
  reject: 'Reject',
  rejected: 'Rejected',
  yes: 'Yes',
  no: 'No',
}

export function verdictWord(text: string): string | null {
  return (
    VERDICT_WORDS[
      text
        .trim()
        .toLowerCase()
        .replace(/[\s-]+/g, '_')
    ] ?? null
  )
}

const VERDICT_HEAD = /^(OK|Not OK|Approved|Approve|Rejected|Reject|Yes|No)(?::\s*([\s\S]*))?$/i

export interface AnswerStep {
  step_path?: string
  answer_schema?: Record<string, unknown> | null
  person_step?: boolean
}

const BUTTON_ANSWER = /^(Approved|Rejected)(?::\s*([\s\S]*))?$/

function buttonDecision(step: AnswerStep | undefined): TaskDecision | undefined {
  if (!step?.answer_schema) return undefined
  const decision = decisionOf(taskFields(step.answer_schema), step.step_path)
  return decision?.kind === 'named' ? decision : undefined
}

function buttonAnswer(output: unknown, step: AnswerStep | undefined): PersonAnswer | null {
  const decision = buttonDecision(step)
  if (!decision || output === null || typeof output !== 'object' || Array.isArray(output)) {
    return null
  }
  const entries = Object.entries(output as Record<string, unknown>)
  const raw = entries.length === 1 && entries[0]![0] === decision.field ? entries[0]![1] : null
  const stored = typeof raw === 'string' ? BUTTON_ANSWER.exec(raw.trim()) : null
  if (!stored) return null
  const yes = stored[1] === 'Approved'
  const ok = decision.words === 'ok'
  return {
    verdict: ok ? (yes ? 'OK' : 'Not OK') : yes ? 'Approved' : 'Rejected',
    note: stored[2]?.trim() || null,
  }
}

function notAPerson(step: AnswerStep | undefined): boolean {
  return step?.person_step === false
}

export function personAnswer(output: unknown, step?: AnswerStep): PersonAnswer | null {
  if (notAPerson(step)) return null
  return buttonAnswer(output, step) ?? namedAnswer(output)
}

export function okWordsAnswer(output: unknown, step: AnswerStep | undefined): string | null {
  const said = buttonAnswer(output, step)
  if (!said) return null
  return said.note ? `${said.verdict}: ${said.note}` : said.verdict
}

function namedAnswer(output: unknown): PersonAnswer | null {
  if (output === null || typeof output !== 'object' || Array.isArray(output)) return null
  const entries = Object.entries(output as Record<string, unknown>)
  const [name, raw] = entries[0] ?? []
  if (entries.length !== 1 || (name !== 'answer' && name !== 'decision')) return null
  if (typeof raw !== 'string' || raw.trim() === '') return null
  const text = raw.trim()
  const known = VERDICT_WORDS[text.toLowerCase().replace(/[\s-]+/g, '_')]
  if (known) return { verdict: text === text.toLowerCase() ? choiceLabel(text) : known, note: null }
  const head = VERDICT_HEAD.exec(text)
  if (head) {
    const word = head[1] as string
    const note = head[2]?.trim()
    return {
      verdict: VERDICT_WORDS[word.toLowerCase().replace(/\s+/g, '_')] ?? word,
      note: note || null,
    }
  }
  return { verdict: choiceWord(text), note: null }
}

const CHOICE_TOKEN = /^[\w-]{1,30}$/
const NOTE_NAME = /note|comment|reason/i

function choiceWord(text: string): string {
  return CHOICE_TOKEN.test(text) ? choiceLabel(text) : text
}

export function personDecisionAnswer(output: unknown, step?: AnswerStep): PersonAnswer | null {
  if (notAPerson(step)) return null
  const named = personAnswer(output, step)
  if (named) return named
  if (output === null || typeof output !== 'object' || Array.isArray(output)) return null
  const entries = Object.entries(output as Record<string, unknown>)
  if (entries.length === 0 || entries.length > 2) return null
  const noteOf = (value: unknown): string | null =>
    typeof value === 'string' && value.trim() !== '' ? value.trim() : null
  const flag = entries.find(([, value]) => typeof value === 'boolean')
  if (flag) {
    const other = entries.find((entry) => entry !== flag)
    if (other && typeof other[1] !== 'string') return null
    return {
      verdict: flag[1] === true ? 'Approve' : 'Reject',
      note: other ? noteOf(other[1]) : null,
    }
  }
  if (entries.length !== 2 || entries.some(([, value]) => typeof value !== 'string')) return null
  const choice =
    entries.find(([name, value]) => !NOTE_NAME.test(name) && CHOICE_TOKEN.test(String(value))) ??
    null
  if (!choice) return null
  const other = entries.find((entry) => entry !== choice)
  return { verdict: choiceLabel(String(choice[1])), note: other ? noteOf(other[1]) : null }
}

const NOT_OK_WORDS = new Set(['reject', 'rejected', 'not ok', 'no'])

export function notOkAnswer(output: unknown, step?: AnswerStep): string | null {
  const answer = personDecisionAnswer(output, step)
  return answer && NOT_OK_WORDS.has(answer.verdict.toLowerCase()) ? answer.verdict : null
}

export function answerRows(
  output: unknown,
  agentText?: ReadonlySet<string>,
  step?: AnswerStep,
): AnswerRow[] | null {
  if (output === null || typeof output !== 'object' || Array.isArray(output)) return null
  const said = okWordsAnswer(output, step)
  const raw = Object.entries(output as Record<string, unknown>)
  const entries: [string, unknown][] = said !== null ? [[raw[0]![0], said]] : raw
  if (entries.length === 0 || entries.length > MAX_ANSWER_ROWS) return null
  const rows: AnswerRow[] = []
  for (const [name, value] of entries) {
    if (name === 'ref' && typeof value === 'string' && MACHINE_REF.test(value)) continue
    const label = humanise(name)
    if (typeof value === 'string' && agentText?.has(name) && value.trim() !== '') {
      rows.push({ label, value, kind: 'markdown' })
    } else if (
      value === null ||
      typeof value === 'string' ||
      typeof value === 'number' ||
      typeof value === 'boolean'
    ) {
      rows.push({ label, value: scalarText(value), kind: 'text' })
    } else if (agentText) {
      rows.push({ label, value: JSON.stringify(value, null, 2), kind: 'json' })
    } else {
      return null
    }
  }
  return rows
}
