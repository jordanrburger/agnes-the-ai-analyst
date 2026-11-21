export type ParamKind =
  | 'text'
  | 'number'
  | 'integer'
  | 'yesno'
  | 'choice'
  | 'date'
  | 'list'
  | 'json'

export interface ParamField {
  name: string
  label: string
  help: string
  required: boolean
  kind: ParamKind
  item: ParamKind | null
  options: string[]
}

type Json = Record<string, unknown>

function isRecord(value: unknown): value is Json {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function words(field: Json): string[] {
  return Array.isArray(field.enum)
    ? field.enum.filter((word): word is string => typeof word === 'string')
    : []
}

function kindOf(field: Json): ParamKind {
  if (Array.isArray(field.enum)) return 'choice'
  if (field.format === 'date') return 'date'
  switch (field.type) {
    case 'boolean':
      return 'yesno'
    case 'integer':
      return 'integer'
    case 'number':
      return 'number'
    case 'string':
      return 'text'
    case 'array': {
      const item = isRecord(field.items) ? kindOf(field.items) : 'json'
      return item === 'json' || item === 'list' ? 'json' : 'list'
    }
    default:
      return 'json'
  }
}

export function paramLabel(name: string): string {
  const text = name.replace(/_/g, ' ').trim()
  return text.charAt(0).toUpperCase() + text.slice(1)
}

export function paramFields(schema: unknown): ParamField[] {
  if (!isRecord(schema) || !isRecord(schema.properties)) return []
  const required = new Set(
    Array.isArray(schema.required)
      ? schema.required.filter((name): name is string => typeof name === 'string')
      : [],
  )
  return Object.entries(schema.properties).flatMap(([name, raw]) => {
    if (!isRecord(raw)) return []
    const kind = kindOf(raw)
    const items = isRecord(raw.items) ? raw.items : null
    const item = kind === 'list' && items ? kindOf(items) : null
    return [
      {
        name,
        label: paramLabel(name),
        help: typeof raw.description === 'string' ? raw.description : '',
        required: required.has(name),
        kind,
        item,
        options: kind === 'choice' ? words(raw) : item === 'choice' && items ? words(items) : [],
      },
    ]
  })
}

const KIND_WORDS: Record<ParamKind, string> = {
  text: 'Text.',
  number: 'A number.',
  integer: 'A whole number.',
  yesno: 'Yes or no.',
  choice: 'One of the listed words.',
  date: 'A date, YYYY-MM-DD.',
  list: 'One value per line.',
  json: 'JSON.',
}

export function paramHelp(field: ParamField): string {
  const kind =
    field.kind === 'list' && field.item
      ? `${KIND_WORDS.list} ${KIND_WORDS[field.item]}`
      : KIND_WORDS[field.kind]
  return [field.help, kind, field.required ? '' : 'Optional.'].filter(Boolean).join(' ')
}

function scalar(kind: ParamKind, text: string): unknown {
  const trimmed = text.trim()
  const parsed = Number(trimmed)
  if (kind === 'integer' && trimmed !== '' && Number.isSafeInteger(parsed)) return parsed
  if (kind === 'number' && trimmed !== '' && Number.isFinite(parsed)) return parsed
  if (kind === 'yesno') return trimmed === 'true' ? true : trimmed === 'false' ? false : text
  return text
}

export function paramValue(field: ParamField, text: string): unknown {
  const trimmed = text.trim()
  if (trimmed === '') return undefined
  if (trimmed.startsWith('$')) return trimmed
  if (field.kind === 'list')
    return text
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean)
      .map((line) => scalar(field.item ?? 'text', line))
  if (field.kind === 'json') {
    try {
      return JSON.parse(text) as unknown
    } catch {
      return text
    }
  }
  return scalar(field.kind, text)
}

export function paramText(field: ParamField, value: unknown): string {
  if (value === undefined || value === null) return ''
  if (field.kind === 'list' && Array.isArray(value)) return value.map(String).join('\n')
  if (field.kind === 'json')
    return typeof value === 'string' ? value : JSON.stringify(value, null, 2)
  if (typeof value === 'boolean') return value ? 'true' : 'false'
  if (typeof value === 'string' || typeof value === 'number') return String(value)
  return JSON.stringify(value)
}

export function paramValues(fields: readonly ParamField[], texts: Record<string, string>): Json {
  const out: Json = {}
  for (const field of fields) {
    const value = paramValue(field, texts[field.name] ?? '')
    if (value !== undefined) out[field.name] = value
  }
  return out
}

export function hasParams(schema: unknown): boolean {
  return paramFields(schema).length > 0
}
