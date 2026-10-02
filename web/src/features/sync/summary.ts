import type { TableRegistryRow } from './types'

export interface SyncSummary {
  total: number
  synced: number
  never: number
  errors: number
  zeroExplain: string | null
}

const STATUS_LABEL: Record<string, string> = {
  pending: 'never synced',
  error: 'failed',
  skipped: 'skipped',
}

function zeroExplain(
  rows: readonly TableRegistryRow[],
  total: number,
  synced: number,
): string | null {
  if (total === 0 || synced > 0) return null
  const groups = new Map<string, number>()
  for (const row of rows) {
    const status = row.last_sync_status || 'pending'
    const reason = row.last_sync_error || ''
    const key = status + '|' + reason
    groups.set(key, (groups.get(key) ?? 0) + 1)
  }
  const parts = [...groups.entries()].map(([key, count]) => {
    const [status, reason] = key.split('|')
    const word = (status && STATUS_LABEL[status]) || status
    return reason ? `${count} ${word} (${reason})` : `${count} ${word}`
  })
  return `0 synced — ${parts.join(', ')}.`
}

export function computeSummary(rows: readonly TableRegistryRow[]): SyncSummary {
  const total = rows.length
  const synced = rows.filter((row) => row.last_sync).length
  const errors = rows.filter((row) => row.last_sync_status === 'error').length
  const never = total - synced
  return { total, synced, never, errors, zeroExplain: zeroExplain(rows, total, synced) }
}
