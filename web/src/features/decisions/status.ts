import type { StatusTone } from '../../patterns'
import type { Decision } from './types'

export const STATUS_VIEWS = [
  { id: 'active', label: 'Active' },
  { id: 'pending', label: 'Waiting for confirmation' },
  { id: 'all', label: 'All' },
] as const

const STATUS_LABELS: Record<string, string> = {
  pending: 'Pending',
  superseded: 'Superseded',
  retired: 'Retired',
  rejected: 'Rejected',
}

export function statusBadge(row: Pick<Decision, 'binding' | 'status' | 'can_confirm'>): {
  label: string
  tone: StatusTone
} {
  if (row.binding) return { label: 'Binding', tone: 'ready' }
  const label = `${STATUS_LABELS[row.status] ?? row.status}, not binding`
  if (row.status !== 'pending') return { label, tone: 'stopped' }
  return { label, tone: row.can_confirm ? 'needs-you' : 'draft' }
}
