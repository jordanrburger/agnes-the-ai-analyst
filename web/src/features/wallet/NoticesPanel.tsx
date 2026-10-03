import { Select, type SelectItem } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { IndexSection } from '../../patterns'
import { WALLET_KEYS, type WalletApi } from './api'
import { NOTICE_COLUMNS } from './columns'
import { errorText } from './format'

const ANY_KIND = 'any'

const KIND_ITEMS: SelectItem[] = [
  { value: ANY_KIND, label: 'Any kind' },
  { value: 'purchase.unresolved', label: 'Unresolved purchase' },
  { value: 'purchase.canceled', label: 'Canceled purchase' },
  { value: 'wallet.topup', label: 'Top-up' },
  { value: 'wallet.outflow_unexplained', label: 'Unexplained outflow' },
  { value: 'wallet.low_balance', label: 'Low balance' },
  { value: 'wallet.scan_halted', label: 'Reconciliation halted' },
  { value: 'wallet.rpc_mismatch', label: 'RPC network mismatch' },
  { value: 'allowance.80', label: 'Allowance 80% used' },
  { value: 'allowance.100', label: 'Allowance used up' },
  { value: 'merchant.new', label: 'New merchant' },
]

export function NoticesPanel({ client }: { client: WalletApi }) {
  const [kind, setKind] = useState('')
  const notices = useQuery({
    queryKey: WALLET_KEYS.notices(kind),
    queryFn: () => client.notices(kind),
  })
  return (
    <IndexSection
      title="Notices"
      actions={
        <Select
          id="wallet-notice-kind"
          aria-label="Notice kind"
          sizing="small"
          items={KIND_ITEMS}
          value={kind || ANY_KIND}
          onValueChange={(value) => setKind(value === ANY_KIND ? '' : value)}
        />
      }
      query={{
        data: notices.data,
        isPending: notices.isPending,
        isError: notices.isError,
        error: notices.error,
      }}
      count={{ noun: 'notice' }}
      body={{
        columns: NOTICE_COLUMNS,
        rowKey: (n) => n.id,
        messages: {
          loading: 'Loading notices…',
          empty: kind ? 'No notices of the selected kind.' : 'No wallet notices yet.',
          failed: notices.error ? 'Failed to load notices: ' + errorText(notices.error) : undefined,
        },
      }}
    />
  )
}
