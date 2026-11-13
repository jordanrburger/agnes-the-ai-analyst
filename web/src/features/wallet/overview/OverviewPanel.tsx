import { AppLink } from '../../../patterns/AppLink'
import { StateView, type QueryLike } from '../../../patterns'
import { SectionCard } from '../../../patterns/SectionCard'
import type { WalletOverview } from '../api/overview'
import { errorText, isNotFound, readableCode } from '../format'
import { AsOf, DOCUMENTATION_PATH, MetricLabel, money, utcText } from '../ui'
import { AttentionQueue, RecentActivity } from './AttentionQueue'
import { FundingGuidance } from './FundingGuidance'
import { MetricCard } from './MetricCard'
import { PENDING_HREF, RECONCILIATION_PATH, SIGNED_HREF, settledHrefs } from './drilldowns'
import { SpendTrendSection } from './SpendChart'
import { useSpendPeriod } from './spend'
import { TopLists } from './TopLists'
import { pluralize } from '../../../patterns/pluralize'

const LEDGER_UNKNOWN_TEXT: Record<string, string> = {
  no_journal_entries: 'no ledger entries yet',
}

const RECONCILIATION_STATUS_TEXT: Record<WalletOverview['reconciliation']['status'], string> = {
  current: 'Current',
  delayed: 'Delayed',
  halted: 'Halted',
}

const HALTED_REASON_TEXT: Record<string, string> = {
  rpc_mismatch: 'RPC mismatch',
}

function haltedReasonText(reason: string): string {
  return HALTED_REASON_TEXT[reason] ?? (/^[a-z_]+$/.test(reason) ? readableCode(reason) : reason)
}

function purchasesText(count: number): string {
  return pluralize(count, 'purchase')
}

function unknownText(reason: string | null | undefined, texts: Record<string, string> = {}) {
  return reason ? `Unknown (${texts[reason] ?? readableCode(reason)})` : 'Unknown'
}

export function OverviewState({ overview }: { overview: QueryLike<WalletOverview> }) {
  if (overview.isPending) return <StateView state="loading" message="Loading wallet…" />
  if (isNotFound(overview.error))
    return (
      <div className="tw:flex tw:flex-col tw:items-center tw:gap-2">
        <StateView state="empty" message="No Agent Wallet is provisioned on this instance." />
        <p className="tw:m-0 tw:text-sm" style={{ color: 'var(--ds-text-secondary)' }}>
          An administrator creates it by generating its operating key with{' '}
          <code>agnes admin wallet key generate</code>; the wallet then appears here.
        </p>
        <AppLink href={`${DOCUMENTATION_PATH}#for-finance-and-admins`}>
          How to set up the Agent Wallet
        </AppLink>
      </div>
    )
  return (
    <StateView state="failed" message={'Failed to load the wallet: ' + errorText(overview.error)} />
  )
}

function ReconciliationCard({ overview }: { overview: WalletOverview }) {
  const r = overview.reconciliation
  const checked = r.checked_at ? utcText(r.checked_at) : null
  return (
    <MetricCard
      metric="reconciliation"
      value={RECONCILIATION_STATUS_TEXT[r.status]}
      unknown={r.status !== 'current'}
      basis={checked ? `Last checked ${checked}` : 'Not checked yet'}
      drill={{ label: 'Open reconciliation', href: RECONCILIATION_PATH }}
    >
      {r.status === 'halted' && r.halted_reason && (
        <span className="tw:text-sm">{`Reason: ${haltedReasonText(r.halted_reason)}`}</span>
      )}
      <details className="tw:text-sm">
        <summary>Technical details</summary>
        <span>
          {r.cursor_block === null
            ? 'Scanned block unknown'
            : `Scanned up to block ${r.cursor_block}`}
        </span>
      </details>
    </MetricCard>
  )
}

function Metrics({ overview }: { overview: WalletOverview }) {
  const { current, chain } = overview
  const observed = chain.observed_at ? utcText(chain.observed_at) : null
  const asOf = utcText(current.as_of)
  const settled = settledHrefs(current)
  return (
    <div
      className="tw:grid tw:gap-4"
      style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(15rem, 1fr))' }}
    >
      <MetricCard
        metric="balance"
        value={chain.balance_usd === null ? unknownText(chain.error) : money(chain.balance_usd)}
        unknown={chain.balance_usd === null}
        basis={observed ? `Read from the chain ${observed}` : 'Not read from the chain'}
        drill={{ label: 'Explain the balance', href: RECONCILIATION_PATH }}
      />
      <MetricCard
        metric="available"
        value={
          current.available_usd === null
            ? unknownText(current.ledger_unknown_reason, LEDGER_UNKNOWN_TEXT)
            : money(current.available_usd)
        }
        unknown={current.available_usd === null}
        basis={asOf ? `From the ledger, as of ${asOf}` : 'From the ledger'}
        drill={{ label: 'See the ledger', href: RECONCILIATION_PATH }}
      />
      <MetricCard
        metric="pending"
        value={money(current.pending_usd)}
        basis={purchasesText(current.pending_count)}
        drill={{ label: 'View pending purchases', href: PENDING_HREF }}
      >
        <div
          role="group"
          aria-label="Signed, not settled"
          className="tw:flex tw:flex-wrap tw:items-baseline tw:gap-x-2 tw:text-sm"
        >
          <span>of which</span>
          <MetricLabel id="signed_pending" />
          <span>{money(current.signed_pending_usd)}</span>
          <span>{purchasesText(current.signed_count)}</span>
          <AppLink href={SIGNED_HREF} className="tw:inline-flex tw:min-h-6 tw:items-center">
            View signed purchases
          </AppLink>
        </div>
      </MetricCard>
      <MetricCard
        metric="settled_today"
        value={money(overview.settled_today_usd)}
        basis="By purchase date, UTC"
        drill={{ label: "View today's settled purchases", href: settled.today }}
      />
      <MetricCard
        metric="settled_month"
        value={money(overview.settled_month_usd)}
        basis="By purchase date, UTC"
        drill={{ label: "View this month's settled purchases", href: settled.month }}
      />
      <ReconciliationCard overview={overview} />
    </div>
  )
}

export interface OverviewPanelProps {
  overview: QueryLike<WalletOverview>
  canChat?: boolean
}

export function OverviewPanel({ overview, canChat = false }: OverviewPanelProps) {
  const period = useSpendPeriod()
  if (!overview.data) return <OverviewState overview={overview} />
  const o = overview.data
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <AttentionQueue overview={o} canChat={canChat} />
      <SectionCard
        id="wallet-figures"
        title="Money in the wallet"
        meta={<AsOf at={o.current.as_of} timezone={o.timezone} />}
      >
        <Metrics overview={o} />
      </SectionCard>
      <SectionCard id="wallet-funding" title="Funding">
        <FundingGuidance {...o} />
      </SectionCard>
      <SpendTrendSection period={period} />
      <TopLists period={period} />
      <RecentActivity overview={o} canChat={canChat} />
    </div>
  )
}
