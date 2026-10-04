import type { Column } from '../../../patterns'
import type { Allowance } from '../api/allowances'
import { usd, when } from '../format'
import { MUTED, StatusBadge } from '../shell/StatusBadge'
import { PersonName } from '../ui'

export const ALLOWANCE_COLUMNS: Column<Allowance>[] = [
  {
    id: 'user',
    header: 'User',
    cell: (a) => (
      <div className="tw:flex tw:flex-col">
        <span>{a.user.email ?? a.user.id}</span>
        {a.user.name && <span className={MUTED}>{a.user.name}</span>}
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
  { id: 'set_by', header: 'Set by', cell: (a) => <PersonName person={a.set_by} /> },
  { id: 'updated', header: 'Updated', cell: (a) => when(a.updated_at) },
]

export function matchesAllowance(a: Allowance, term: string): boolean {
  const q = term.trim().toLowerCase()
  return (
    !q || [a.user.email, a.user.name, a.user.id].some((v) => (v ?? '').toLowerCase().includes(q))
  )
}
