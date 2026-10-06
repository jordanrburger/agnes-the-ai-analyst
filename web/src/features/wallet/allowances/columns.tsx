import { Badge } from '@keboola/design'
import type { Column } from '../../../patterns'
import type { Allowance } from '../api/allowances'
import { MUTED } from '../shell/StatusBadge'
import { money, PersonName, SortHeader, utcText } from '../ui'
import { nextOrder, type AllowanceSort, type AllowanceSortKey } from './sort'
import { headroom, utilisation, type Level } from './usage'

const STACK = 'tw:flex tw:flex-col tw:gap-1'

const LEVEL_TEXT: Record<Level, string> = {
  ok: 'Under 80% used',
  eighty: '80% used or more',
  full: 'Fully used',
  over: 'Over the limit',
  unknown: 'Utilisation unknown',
}

const LEVEL_COLOR: Record<Level, string> = {
  ok: 'var(--ds-primary)',
  eighty: 'var(--ds-accent-warn-line)',
  full: 'var(--ds-accent-danger-line)',
  over: 'var(--ds-accent-danger-line)',
  unknown: 'var(--ds-border)',
}

function Meter({
  limit,
  used,
  pending,
  label,
}: {
  limit: string
  used: string
  pending: string
  label: string
}) {
  const u = utilisation(limit, used, pending)
  const shown = u.level === 'unknown' ? 'unknown' : `${u.percent}%`
  const width = Math.min(u.percent, 100)
  return (
    <div className={STACK}>
      <div
        role="meter"
        aria-label={`Utilisation ${label}`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={width}
        aria-valuetext={`${shown}, ${LEVEL_TEXT[u.level]}`}
        data-level={u.level}
        style={{ height: 6, borderRadius: 3, background: 'var(--ds-surface-sunken)' }}
      >
        <div
          style={{
            height: '100%',
            borderRadius: 3,
            width: `${width}%`,
            background: LEVEL_COLOR[u.level],
          }}
        />
      </div>
      <span className={MUTED}>{`${shown} · ${LEVEL_TEXT[u.level]}`}</span>
    </div>
  )
}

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
      <Meter limit={limit} used={used} pending={pending} label={period} />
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

export function allowanceColumns(
  sort: AllowanceSort,
  onSort: (key: AllowanceSortKey) => void,
): Column<Allowance>[] {
  const header = (key: AllowanceSortKey, label: string, noun: string) => (
    <SortHeader
      label={label}
      noun={noun}
      active={sort.key === key}
      order={sort.order}
      nextOrder={nextOrder(sort, key)}
      onSort={() => onSort(key)}
    />
  )
  return [
    {
      id: 'person',
      header: header('person', 'Person', 'person'),
      cell: (a) => <PersonName person={a.user} detail />,
    },
    {
      id: 'daily',
      header: header('daily', 'Today', 'utilisation today'),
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
      header: header('monthly', 'This month', 'utilisation this month'),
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
    { id: 'set_by', header: 'Set by', cell: (a) => <PersonName person={a.set_by} detail /> },
    {
      id: 'updated',
      header: header('updated', 'Updated', 'update time'),
      cell: (a) => utcText(a.updated_at) ?? 'Time not recorded',
    },
  ]
}

export function matchesAllowance(a: Allowance, term: string): boolean {
  const q = term.trim().toLowerCase()
  return (
    !q || [a.user.email, a.user.name, a.user.id].some((v) => (v ?? '').toLowerCase().includes(q))
  )
}
