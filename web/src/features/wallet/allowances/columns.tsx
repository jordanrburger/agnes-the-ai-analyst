import type { Column } from '../../../patterns'
import type { Allowance } from '../api/allowances'
import { usd, when } from '../format'
import { MUTED, StatusBadge } from '../shell/StatusBadge'

export const ALLOWANCE_COLUMNS: Column<Allowance>[] = [
  {
    id: 'user',
    header: 'User',
    cell: (a) => (
      <div className="tw:flex tw:flex-col">
        <span>{a.email ?? a.user_id}</span>
        {a.name && <span className={MUTED}>{a.name}</span>}
      </div>
    ),
  },
  { id: 'daily', header: 'Daily limit', className: 'num', cell: (a) => usd(a.daily_usd) },
  { id: 'monthly', header: 'Monthly limit', className: 'num', cell: (a) => usd(a.monthly_usd) },
  {
    id: 'frozen',
    header: 'Frozen',
    cell: (a) => (a.frozen ? <StatusBadge value="frozen" /> : <span className={MUTED}>No</span>),
  },
  { id: 'set_by', header: 'Set by', cell: (a) => a.set_by },
  { id: 'updated', header: 'Updated', cell: (a) => when(a.updated_at) },
]

export function matchesAllowance(a: Allowance, term: string): boolean {
  const q = term.trim().toLowerCase()
  return !q || [a.email, a.name, a.user_id].some((v) => (v ?? '').toLowerCase().includes(q))
}
