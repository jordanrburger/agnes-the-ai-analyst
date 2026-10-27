export type TaskFieldKind = 'text' | 'choice' | 'number' | 'integer' | 'boolean' | 'json'

export interface TaskField {
  name: string
  kind: TaskFieldKind
  required: boolean
  choices: string[]
}

export type TaskValue = string | boolean

type JsonSchema = {
  type?: string
  enum?: unknown[]
  properties?: Record<string, JsonSchema>
  required?: string[]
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
    return { name, kind, required: required.has(name), choices }
  })
}

export function initialValues(fields: TaskField[]): Record<string, TaskValue> {
  return Object.fromEntries(fields.map((f) => [f.name, f.kind === 'boolean' ? false : '']))
}

export type BuiltAnswer = { answer: Record<string, unknown> } | { problem: string }

export function buildAnswer(fields: TaskField[], values: Record<string, TaskValue>): BuiltAnswer {
  const answer: Record<string, unknown> = {}
  for (const field of fields) {
    const raw = values[field.name]
    if (field.kind === 'boolean') {
      answer[field.name] = raw === true
      continue
    }
    const text = typeof raw === 'string' ? raw.trim() : ''
    if (text === '') {
      if (field.required) return { problem: `${field.name} needs an answer.` }
      continue
    }
    if (field.kind === 'text' || field.kind === 'choice') {
      answer[field.name] = typeof raw === 'string' ? raw : text
    } else if (field.kind === 'number' || field.kind === 'integer') {
      const parsed = Number(text)
      if (!Number.isFinite(parsed) || (field.kind === 'integer' && !Number.isInteger(parsed))) {
        return {
          problem: `${field.name} must be ${field.kind === 'integer' ? 'a whole number' : 'a number'}.`,
        }
      }
      answer[field.name] = parsed
    } else {
      try {
        answer[field.name] = JSON.parse(text)
      } catch {
        return { problem: `${field.name} must be valid JSON.` }
      }
    }
  }
  return { answer }
}
