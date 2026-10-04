import type { Column } from '../../../patterns'
import type { FinancePurchase } from '../api/purchases'
import { explorerUrl, shortHash, usd, when } from '../format'
import { Dash, StatusBadge } from '../shell/StatusBadge'

function TxLink({ network, hash }: { network: string; hash: string }) {
  const href = explorerUrl(network, 'tx', hash)
  const label = shortHash(hash)
  if (!href) return <code title={hash}>{label}</code>
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" title={hash}>
      {label}
    </a>
  )
}

export const PURCHASE_COLUMNS: Column<FinancePurchase>[] = [
  { id: 'time', header: 'Time', cell: (p) => when(p.reserved_at) },
  { id: 'user', header: 'User', cell: (p) => p.funding_user_id },
  { id: 'agent', header: 'Agent', cell: (p) => p.agent_id },
  {
    id: 'merchant',
    header: 'Merchant',
    cell: (p) => <span title={p.url}>{p.merchant_origin ?? p.merchant_id ?? <Dash />}</span>,
  },
  { id: 'amount', header: 'Amount', className: 'num', cell: (p) => usd(p.amount_usd) },
  {
    id: 'state',
    header: 'State',
    cell: (p) => (
      <span title={p.refusal ?? undefined}>
        <StatusBadge value={p.state} />
      </span>
    ),
  },
  {
    id: 'tx',
    header: 'Transaction',
    cell: (p) => (p.tx_hash ? <TxLink network={p.network} hash={p.tx_hash} /> : <Dash />),
  },
  {
    id: 'response',
    header: 'Response',
    cell: (p) => (p.response_status === null ? <Dash /> : String(p.response_status)),
  },
]
