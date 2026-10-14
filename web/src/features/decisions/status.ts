import type { Decision } from './types'

export const STATUS_VIEWS = [
  { id: 'active', label: 'Active' },
  { id: 'pending', label: 'Waiting for confirmation' },
  { id: 'all', label: 'All' },
] as const

export type StatusTone = 'green' | 'amber-inverse' | 'gray-inverse'

const STATUS_LABELS: Record<string, string> = {
  pending: 'Waiting for confirmation',
  superseded: 'Superseded',
  retired: 'Retired',
  rejected: 'Rejected',
}

export function statusBadge(row: Pick<Decision, 'binding' | 'status'>): {
  label: string
  color: StatusTone
} {
  if (row.binding) return { label: 'Binding', color: 'green' }
  const label = `${STATUS_LABELS[row.status] ?? row.status}, not binding`
  return { label, color: row.status === 'pending' ? 'amber-inverse' : 'gray-inverse' }
}
