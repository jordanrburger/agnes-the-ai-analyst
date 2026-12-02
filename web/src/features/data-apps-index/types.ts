import type { components } from '../../api/schema'
import type { AdminAppRow } from '../admin-apps/api'

export type DataAppRow = components['schemas']['DataAppOut']

export type AppListApp = DataAppRow & { admin?: AdminAppRow }

export interface AppOpens {
  total: number
  people: number
}

export function opensOf(row: DataAppRow): AppOpens | null {
  const counted = row as DataAppRow & { opens_total?: number | null; opens_unique?: number | null }
  if (counted.opens_total === null || counted.opens_total === undefined) return null
  return { total: counted.opens_total, people: counted.opens_unique ?? 0 }
}

export function ownerOf(
  row: Pick<DataAppRow, 'kind' | 'source_ref' | 'owner_email'>,
): string | null {
  return row.kind === 'linked' && row.source_ref ? null : row.owner_email
}
