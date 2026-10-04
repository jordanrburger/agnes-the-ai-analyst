import { Badge } from '@keboola/design'
import type { Column } from '../../../patterns'
import type { Allowance } from '../api/allowances'
import { MUTED } from '../shell/StatusBadge'
import { money, PersonName, utcText } from '../ui'
import { headroom } from './usage'

const STACK = 'tw:flex tw:flex-col tw:gap-1'

function Usage({
  limit,
  used,
  pending,
  period,
}: {
  limit: string
  used: string
  pending: string
  period: 'today' | 'this month'
}) {
  const left = headroom(limit, used, pending)
  return (
    <div className={STACK}>
      <span>{`${money(used)} used + ${money(pending)} pending of ${money(limit)}`}</span>
      <span className={MUTED}>
        {left.kind === 'left'
          ? `up to ${money(left.usd)} left`
          : left.kind === 'none'
            ? `Nothing left ${period}`
            : 'What is left is unknown'}
      </span>
    </div>
  )
}

function Frozen({ allowance }: { allowance: Allowance }) {
  if (!allowance.frozen) return <span className={MUTED}>No</span>
  return (
    <div className={STACK}>
      <span>
        <Badge color="blue-inverse">Frozen</Badge>
      </span>
      <span className="tw:inline-flex tw:gap-1">
        <span className={MUTED}>by</span>
        <PersonName person={allowance.frozen_by} />
      </span>
      <span className={MUTED}>
        {allowance.frozen_at ? utcText(allowance.frozen_at) : 'Time not recorded'}
      </span>
      <span className="tw:whitespace-pre-wrap">
        {allowance.frozen_reason || 'No reason recorded'}
      </span>
    </div>
  )
}

export const ALLOWANCE_COLUMNS: Column<Allowance>[] = [
  {
    id: 'person',
    header: 'Person',
    cell: (a) => (
      <div className={STACK}>
        <PersonName person={a.user} />
        {!a.user.deleted && a.user.email && a.user.name && (
          <span className={MUTED}>{a.user.email}</span>
        )}
      </div>
    ),
  },
  {
    id: 'daily',
    header: 'Today',
    cell: (a) => (
      <Usage
        limit={a.daily_usd}
        used={a.used_today_usd}
        pending={a.pending_today_usd}
        period="today"
      />
    ),
  },
  {
    id: 'monthly',
    header: 'This month',
    cell: (a) => (
      <Usage
        limit={a.monthly_usd}
        used={a.used_month_usd}
        pending={a.pending_month_usd}
        period="this month"
      />
    ),
  },
  { id: 'frozen', header: 'Frozen', cell: (a) => <Frozen allowance={a} /> },
  { id: 'set_by', header: 'Set by', cell: (a) => <PersonName person={a.set_by} /> },
  {
    id: 'updated',
    header: 'Updated',
    cell: (a) => utcText(a.updated_at) ?? 'Time not recorded',
  },
]

export function matchesAllowance(a: Allowance, term: string): boolean {
  const q = term.trim().toLowerCase()
  return (
    !q || [a.user.email, a.user.name, a.user.id].some((v) => (v ?? '').toLowerCase().includes(q))
  )
}
