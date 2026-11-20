import { FieldItem } from '@keboola/design'
import { useRef, useState } from 'react'
import {
  EditableRows,
  type EditableColumn,
  type EditableRowEntry,
  type RowValues,
} from '../../../patterns'
import type { CustomFieldProps, FormField } from '../../../patterns/FormPage'
import { isObj } from '../present'

export type FieldType = 'string' | 'number' | 'int' | 'bool' | 'list' | 'enum'

export interface OutputRow {
  key: string
  name: string
  type: FieldType
  words: string
  required: boolean
  raw?: unknown
}

const MAX_FIELDS = 50
const FIELD_NAME = /^[A-Za-z0-9_-]+$/
const TOKENS: Record<string, FieldType> = {
  string: 'string',
  number: 'number',
  int: 'int',
  integer: 'int',
  bool: 'bool',
  boolean: 'bool',
}

const TYPE_OPTIONS = [
  { value: 'string', label: 'Text' },
  { value: 'number', label: 'Number' },
  { value: 'int', label: 'Whole number' },
  { value: 'bool', label: 'Yes or no' },
  { value: 'list', label: 'List of text' },
  { value: 'enum', label: 'One of a few words' },
]

function wordsOf(text: string): string[] {
  return text
    .split(',')
    .map((word) => word.trim())
    .filter(Boolean)
}

function shapeOf(spec: unknown): { type: FieldType; words: string } | null {
  if (typeof spec === 'string') {
    const type = TOKENS[spec.trim()]
    return type ? { type, words: '' } : null
  }
  if (!Array.isArray(spec)) return null
  if (spec.length === 1 && spec[0] === 'string') return { type: 'list', words: '' }
  const words = spec.filter(
    (word): word is string =>
      typeof word === 'string' && word !== '' && word.trim() === word && !word.includes(','),
  )
  if (spec.length >= 2 && words.length === spec.length && new Set(words).size === words.length)
    return { type: 'enum', words: words.join(', ') }
  return null
}

export function flatRows(schema: unknown): OutputRow[] | null {
  if (schema === undefined || schema === null) return []
  if (!isObj(schema)) return null
  const entries = Object.entries(schema)
  if (entries.length > MAX_FIELDS) return null
  const rows: OutputRow[] = []
  for (const [index, [key, spec]] of entries.entries()) {
    const optional = key.endsWith('?')
    const name = optional ? key.slice(0, -1) : key
    const shape = shapeOf(spec)
    if (!FIELD_NAME.test(name) || !shape) return null
    rows.push({ key: `field-${index}`, name, ...shape, required: !optional, raw: spec })
  }
  return rows
}

function specOf(type: FieldType, words: string): unknown {
  if (type === 'list') return ['string']
  if (type === 'enum') return wordsOf(words)
  return type
}

export function schemaOf(
  entries: readonly EditableRowEntry<OutputRow>[],
): Record<string, unknown> | null {
  if (entries.length === 0) return null
  const out: Record<string, unknown> = {}
  for (const { row, values } of entries) {
    const name = (values.name ?? '').trim()
    const type = (values.type || 'string') as FieldType
    const words = wordsOf(values.words ?? '').join(', ')
    const same =
      row.raw !== undefined && type === row.type && (type !== 'enum' || words === row.words)
    out[values.required === 'false' ? `${name}?` : name] = same ? row.raw : specOf(type, words)
  }
  return out
}

export function schemaText(schema: unknown): string {
  return schema === undefined || schema === null ? '' : JSON.stringify(schema)
}

function initialOf(row: OutputRow): RowValues {
  return {
    name: row.name,
    type: row.type,
    words: row.words,
    required: row.required ? 'true' : 'false',
  }
}

function unchanged(
  rows: readonly OutputRow[],
  entries: readonly EditableRowEntry<OutputRow>[],
): boolean {
  return (
    entries.length === rows.length &&
    entries.every(({ row, values }, index) => {
      if (row !== rows[index]) return false
      const start = initialOf(row)
      return Object.keys(start).every((key) => (values[key] ?? '') === start[key])
    })
  )
}

const COLUMNS: EditableColumn[] = [
  {
    id: 'name',
    header: 'Name',
    kind: 'text',
    placeholder: 'summary',
    validate: (value, _values, all) => {
      const name = value.trim()
      if (!name) return 'Name the field.'
      if (!FIELD_NAME.test(name)) return 'Use letters, digits, _ or - only.'
      if (all.filter((other) => (other.name ?? '').trim() === name).length > 1)
        return 'Another field has this name.'
      return undefined
    },
  },
  {
    id: 'type',
    header: 'Type',
    kind: 'select',
    options: TYPE_OPTIONS,
    validate: (value) => (value ? undefined : 'Pick a type.'),
  },
  {
    id: 'words',
    header: 'Words',
    kind: 'text',
    placeholder: 'low, medium, high',
    enabledWhen: (values) => values.type === 'enum',
    validate: (value) => {
      const words = wordsOf(value)
      if (words.length < 2) return 'Two or more words, separated by commas.'
      if (new Set(words).size !== words.length) return 'Each word once.'
      return undefined
    },
  },
  { id: 'required', header: 'Required', kind: 'toggle' },
]

function parsed(value: string): unknown {
  if (!value) return null
  try {
    return JSON.parse(value) as unknown
  } catch {
    return null
  }
}

function OutputFieldsEditor({
  label,
  help,
  value,
  onChange,
  empty,
}: CustomFieldProps & { empty: string }) {
  const [start] = useState(() => ({ text: value, rows: flatRows(parsed(value)) ?? [] }))
  const added = useRef(0)
  return (
    <FieldItem label={label} help={help} labelling="aria-labelledby">
      {() => (
        <EditableRows<OutputRow>
          label={label}
          rows={start.rows}
          rowKey={(row) => row.key}
          rowLabel={(row) => row.name || `new field ${row.key.slice(4)}`}
          columns={COLUMNS}
          initial={initialOf}
          empty={empty}
          removable
          add={{
            label: 'Add a field',
            create: () => {
              added.current += 1
              return {
                key: `new-${added.current}`,
                name: '',
                type: 'string',
                words: '',
                required: true,
              }
            },
          }}
          onChange={(entries, invalid) => {
            if (invalid > 0) return
            const next = unchanged(start.rows, entries) ? start.text : schemaText(schemaOf(entries))
            if (next !== value) onChange(next)
          }}
        />
      )}
    </FieldItem>
  )
}

export function outputFieldsField(spec: {
  name: string
  label: string
  help?: string
  empty: string
  problems?: readonly string[]
}): FormField {
  return {
    kind: 'custom',
    name: spec.name,
    label: spec.label,
    help: spec.help,
    problems: spec.problems,
    render: (field) => <OutputFieldsEditor {...field} empty={spec.empty} />,
  }
}
