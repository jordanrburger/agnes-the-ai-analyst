import { Badge } from '@keboola/design'
import type { WalletOverview } from '../api/overview'
import { scanFailureText } from '../reconciliation/text'
import { networkLabel } from './network'
import { WalletStatus } from './StatusBadge'

type Reconciliation = WalletOverview['reconciliation']

export function agoText(at: string, now: number): string | null {
  const then = Date.parse(at)
  if (Number.isNaN(then)) return null
  const minutes = Math.max(0, Math.floor((now - then) / 60_000))
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.floor(minutes / 60)
  if (hours < 48) return `${hours} h ago`
  return `${Math.floor(hours / 24)} days ago`
}

export function freshnessText(reconciliation: Reconciliation, now: number = Date.now()): string {
  const ago = reconciliation.checked_at ? agoText(reconciliation.checked_at, now) : null
  if (reconciliation.status === 'halted') return 'Reconciliation halted'
  if (reconciliation.status === 'delayed') {
    const through = reconciliation.checked_through
      ? agoText(reconciliation.checked_through, now)
      : null
    const progress = through
      ? `Reconciliation delayed, payments checked up to ${through}`
      : ago
        ? `Reconciliation delayed, last checked ${ago}`
        : 'Reconciliation delayed'
    return reconciliation.failure
      ? `${progress}: ${scanFailureText(reconciliation.failure)}`
      : progress
  }
  return ago ? `Reconciled ${ago}` : 'Reconciliation not checked yet'
}

const STATUS_TEXT: Record<string, string> = { active: 'Active', frozen: 'Frozen' }

export function WalletStatusLine({ overview }: { overview: WalletOverview }) {
  const status = STATUS_TEXT[overview.status] ?? overview.status
  const reconciliation = overview.reconciliation
  return (
    <span
      aria-label="Wallet status"
      className="tw:mt-2 tw:flex tw:flex-wrap tw:items-center tw:gap-2"
    >
      <Badge color={overview.funds === 'real' ? 'amber-inverse' : 'gray-inverse'}>
        {overview.funds === 'real' ? 'Real funds' : 'Test funds'}
      </Badge>
      <span>{networkLabel(overview.network)}</span>
      <WalletStatus value={overview.status} label={status} />
      <span title={reconciliation.checked_at ?? undefined}>
        {reconciliation.status === 'current' ? (
          <span style={{ color: 'var(--ds-text-secondary)' }}>{freshnessText(reconciliation)}</span>
        ) : (
          <WalletStatus value={reconciliation.status} label={freshnessText(reconciliation)} />
        )}
      </span>
      {reconciliation.failure_detail ? (
        <span style={{ color: 'var(--ds-text-secondary)' }}>{reconciliation.failure_detail}</span>
      ) : null}
    </span>
  )
}
