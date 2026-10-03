import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { IndexSection, type FacetSelection } from '../../patterns'
import { WALLET_KEYS, type WalletApi } from './api'
import { NOTICE_COLUMNS, NOTICE_FACETS } from './columns'
import { errorText } from './format'

export function NoticesPanel({ client }: { client: WalletApi }) {
  const [selection, setSelection] = useState<FacetSelection>({})
  const notices = useQuery({ queryKey: WALLET_KEYS.notices, queryFn: client.notices })
  return (
    <IndexSection
      title="Notices"
      query={{
        data: notices.data,
        isPending: notices.isPending,
        isError: notices.isError,
        error: notices.error,
      }}
      facets={{
        label: 'Filter notices',
        list: NOTICE_FACETS,
        selection,
        onChange: setSelection,
      }}
      count={{ noun: 'notice' }}
      body={{
        columns: NOTICE_COLUMNS,
        rowKey: (n) => n.id,
        messages: {
          loading: 'Loading notices…',
          empty: 'No wallet notices yet.',
          nothingFound: 'No notices of the selected kind.',
          failed: notices.error ? 'Failed to load notices: ' + errorText(notices.error) : undefined,
        },
      }}
    />
  )
}
