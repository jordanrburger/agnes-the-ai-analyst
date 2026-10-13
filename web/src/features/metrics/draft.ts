import { GRAINS } from './state'
import type { Contract, ContractFields } from './types'

export interface DraftRow {
  key: string
  text: string
}

export interface Draft {
  time_column: string
  time_column_cast: ContractFields['time_column_cast']
  predicates: DraftRow[]
  dimensions: DraftRow[]
  grains: string[]
  maxAgeS: number
}

let counter = 0

export function newRowKey(): string {
  counter += 1
  return `row-${counter}`
}

export function toRows(values: readonly string[]): DraftRow[] {
  return values.map((text) => ({ key: newRowKey(), text }))
}

export function draftFrom(fields: ContractFields, maxAgeS: number): Draft {
  return {
    time_column: fields.time_column,
    time_column_cast: fields.time_column_cast,
    predicates: toRows(fields.required_predicates),
    dimensions: toRows(fields.dimensions),
    grains: GRAINS.filter((g) => fields.grains.includes(g)),
    maxAgeS,
  }
}

export function fieldsOf(draft: Draft): ContractFields {
  return {
    time_column: draft.time_column.trim(),
    time_column_cast: draft.time_column_cast,
    required_predicates: draft.predicates.map((r) => r.text.trim()),
    dimensions: draft.dimensions.map((r) => r.text.trim()),
    grains: [...draft.grains],
  }
}

export function contractOf(draft: Draft, table: string, aggregate: string): Contract {
  const { time_column_cast: cast, ...fields } = fieldsOf(draft)
  return {
    table,
    aggregate,
    timezone: 'UTC',
    ...fields,
    ...(cast ? { time_column_cast: cast } : {}),
  }
}

export function sameDraft(a: Draft, b: Draft): boolean {
  return (
    a.time_column === b.time_column &&
    a.time_column_cast === b.time_column_cast &&
    a.maxAgeS === b.maxAgeS &&
    a.grains.join() === b.grains.join() &&
    a.predicates.map((r) => r.text).join('\u0000') ===
      b.predicates.map((r) => r.text).join('\u0000') &&
    a.dimensions.map((r) => r.text).join('\u0000') ===
      b.dimensions.map((r) => r.text).join('\u0000')
  )
}
