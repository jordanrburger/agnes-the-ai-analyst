import { Button, Select, type SelectItem } from '@keboola/design'
import { useInfiniteQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { IndexSection } from '../../../patterns'
import { NOTICE_LIMIT, noticesKeys, type NoticeCursor, type NoticesApi } from '../api/notices'
import { errorText } from '../format'
import { NOTICE_COLUMNS } from './columns'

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

export function NoticesPanel({ client }: { client: NoticesApi }) {
  const [kind, setKind] = useState('')
  const notices = useInfiniteQuery({
    queryKey: noticesKeys.list(kind),
    queryFn: ({ pageParam }) => client.list(kind, pageParam),
    initialPageParam: undefined as NoticeCursor | undefined,
    getNextPageParam: (last) => {
      const oldest = last[last.length - 1]
      return last.length === NOTICE_LIMIT && oldest
        ? { before: oldest.created_at, id: oldest.id }
        : undefined
    },
  })
  const rows = notices.data?.pages.flat()
  return (
    <>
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
          data: rows,
          isPending: notices.isPending,
          isError: notices.isError && !notices.isFetchNextPageError,
          error: notices.isFetchNextPageError ? null : notices.error,
        }}
        count={{ noun: 'notice' }}
        body={{
          columns: NOTICE_COLUMNS,
          rowKey: (n) => n.id,
          messages: {
            loading: 'Loading notices…',
            empty: kind ? 'No notices of the selected kind.' : 'No wallet notices yet.',
            failed: notices.error
              ? 'Failed to load notices: ' + errorText(notices.error)
              : undefined,
          },
        }}
      />
      {notices.isFetchNextPageError && (
        <p role="alert">Failed to load older notices: {errorText(notices.error)}</p>
      )}
      {notices.hasNextPage && (
        <Button
          type="button"
          variant="outline"
          size="small"
          disabled={notices.isFetchingNextPage}
          onClick={() => void notices.fetchNextPage()}
        >
          {notices.isFetchingNextPage ? 'Loading…' : 'Load older'}
        </Button>
      )}
    </>
  )
}
