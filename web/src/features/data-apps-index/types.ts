import type { components } from '../../api/schema'

export type DataAppRow = components['schemas']['DataAppOut']

export interface AppOpens {
  total: number
  people: number
}

export function opensOf(row: DataAppRow): AppOpens | null {
  const counted = row as DataAppRow & { opens_total?: number | null; opens_unique?: number | null }
  if (counted.opens_total === null || counted.opens_total === undefined) return null
  return { total: counted.opens_total, people: counted.opens_unique ?? 0 }
}
