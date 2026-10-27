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
