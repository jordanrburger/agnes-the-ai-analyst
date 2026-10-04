import { Button } from '@keboola/design'
import { FactList, StateView, type QueryLike } from '../../../patterns'
import { SectionCard } from '../../../patterns/SectionCard'
import type { WalletOverview } from '../api/overview'
import { balanceText, errorText, explorerUrl, isNotFound, usd } from '../format'
import { StatusBadge } from '../shell/StatusBadge'
import type { Toast } from '../shell/toast'

export function OverviewState({ overview }: { overview: QueryLike<WalletOverview> }) {
  if (overview.isPending) return <StateView state="loading" message="Loading wallet…" />
  if (isNotFound(overview.error))
    return <StateView state="empty" message="No Agent Wallet is provisioned on this instance." />
  return (
    <StateView state="failed" message={'Failed to load the wallet: ' + errorText(overview.error)} />
  )
}

function AddressValue({ overview, toast }: { overview: WalletOverview; toast: Toast }) {
  const href = explorerUrl(overview.network, 'address', overview.address)
  const copy = () => {
    const clipboard = typeof navigator !== 'undefined' ? navigator.clipboard : undefined
    if (!clipboard) {
      toast('Copy is not available in this browser', 'error')
      return
    }
    clipboard.writeText(overview.address).then(
      () => toast('Address copied', 'success'),
      () => toast('Copy failed', 'error'),
    )
  }
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
      <code className="tw:break-all">{overview.address}</code>
      <Button type="button" size="small" variant="outline" onClick={copy}>
        Copy address
      </Button>
      {href && (
        <a href={href} target="_blank" rel="noopener noreferrer">
          View on Basescan
        </a>
      )}
    </div>
  )
}

export function OverviewPanel({
  overview,
  toast,
}: {
  overview: QueryLike<WalletOverview>
  toast: Toast
}) {
  if (!overview.data) return <OverviewState overview={overview} />
  const o = overview.data
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <SectionCard id="wallet-balance" title="Balance and spend">
        <FactList
          layout="grid"
          facts={[
            { label: 'On-chain balance', value: balanceText(o.chain.balance_usd, o.chain.error) },
            { label: 'Pending Purchases', value: usd(o.current.pending_usd) },
            { label: 'Settled today', value: usd(o.settled_today_usd) },
            { label: 'Settled this month', value: usd(o.settled_month_usd) },
            { label: 'Signed, awaiting settlement', value: String(o.current.signed_count) },
          ]}
        />
      </SectionCard>
      <SectionCard id="wallet-identity" title="Wallet">
        <FactList
          facts={[
            { label: 'Address', value: <AddressValue overview={o} toast={toast} /> },
            { label: 'Network', value: o.network },
            { label: 'Status', value: <StatusBadge value={o.status} /> },
            {
              label: 'Scanned up to block',
              value:
                o.reconciliation.cursor_block === null
                  ? 'Unknown'
                  : String(o.reconciliation.cursor_block),
            },
          ]}
        />
      </SectionCard>
    </div>
  )
}
