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
      if (field.required) return { problem: `${field.label} needs an answer.`, field: field.name }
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
  kind: 'boolean'
  note: string | undefined
}

export function decisionOf(fields: TaskField[]): TaskDecision | undefined {
  const flags = fields.filter((field) => field.kind === 'boolean')
  const flag = flags.length === 1 ? flags[0] : undefined
  if (flag && fields.length <= 2) {
    const note = fields.find((field) => field !== flag)
    if (!note) return { field: flag.name, kind: 'boolean', note: undefined }
    return note.kind === 'text' && !note.required
      ? { field: flag.name, kind: 'boolean', note: note.name }
      : undefined
  }
  return undefined
}

export function decisionAnswer(
  decision: TaskDecision,
  approved: boolean,
  note: string,
): Record<string, unknown> {
  const text = note.trim()
  return decision.note && text
    ? { [decision.field]: approved, [decision.note]: text }
    : { [decision.field]: approved }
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

export function agentTextFields(body: unknown): ReadonlySet<string> | undefined {
  if (body === null || typeof body !== 'object' || Array.isArray(body)) return undefined
  const step = body as Record<string, unknown>
  const schema = step.output_schema
  if (!('agent' in step) || schema === null || typeof schema !== 'object' || Array.isArray(schema))
    return undefined
  const names = Object.entries(schema as Record<string, unknown>)
    .filter(([, type]) => typeof type === 'string' && type.trim() === 'string')
    .map(([key]) => (key.endsWith('?') ? key.slice(0, -1) : key))
  return new Set(names)
}

export function answerRows(output: unknown, agentText?: ReadonlySet<string>): AnswerRow[] | null {
  if (output === null || typeof output !== 'object' || Array.isArray(output)) return null
  const entries = Object.entries(output as Record<string, unknown>)
  if (entries.length === 0 || entries.length > MAX_ANSWER_ROWS) return null
  const rows: AnswerRow[] = []
  for (const [name, value] of entries) {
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
