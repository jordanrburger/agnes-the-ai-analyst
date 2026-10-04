import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { IndexBody } from '../../../patterns'
import {
  purchasesApi,
  purchasesKeys,
  type PurchaseOrder,
  type PurchaseSort,
} from '../api/purchases'
import { errorText } from '../format'
import { nextOrder, purchaseColumns, type SortState } from '../purchases/columns'
import { SpaLink } from '../purchases/SpaLink'
import { DEFAULT_ORDER, DEFAULT_SORT } from '../purchases/search'
import { MUTED } from '../shell/StatusBadge'
import { useWalletApi } from '../shell/useWalletOverview'
import { AsOf } from '../ui'
import { purchasesListHref } from './hrefs'

export type RecordKey = 'user' | 'merchant' | 'mandate'

const HIDDEN_COLUMN: Record<RecordKey, string> = {
  user: 'user',
  merchant: 'merchant',
  mandate: '',
}

export interface RecordPurchasesProps {
  by: RecordKey
  id: string
}

export function RecordPurchases({ by, id }: RecordPurchasesProps) {
  const api = useWalletApi()
  const client = useMemo(() => purchasesApi(api), [api])
  const [sort, setSort] = useState<{ sort: PurchaseSort; order: PurchaseOrder }>({
    sort: DEFAULT_SORT,
    order: DEFAULT_ORDER,
  })
  const search = { [by]: id, sort: sort.sort, order: sort.order }
  const query = useQuery({
    queryKey: purchasesKeys.page(search),
    queryFn: () => client.list(search),
  })
  const state: SortState = {
    ...sort,
    onSort: (next) =>
      setSort((current) => ({
        sort: next,
        order: nextOrder(next, { ...current, onSort: state.onSort }),
      })),
  }
  const columns = purchaseColumns(state).filter((c) => c.id !== HIDDEN_COLUMN[by])
  const page = query.data
  const rows = page?.purchases
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <IndexBody
        columns={columns}
        rows={rows}
        rowKey={(p) => p.id}
        state={
          query.isPending ? 'loading' : query.isError ? 'failed' : rows?.length ? 'ready' : 'empty'
        }
        messages={{
          loading: 'Loading purchases…',
          empty: 'No purchases yet.',
          failed: `Failed to load purchases: ${query.error ? errorText(query.error) : 'unknown error'}`,
        }}
      />
      <p className={`${MUTED} tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-sm`}>
        {page && !page.last_page && (
          <span>{`Showing the first ${page.purchases.length} of ${page.total}.`}</span>
        )}
        {page && <AsOf at={page.as_of} />}
        <SpaLink href={purchasesListHref(by, id)}>View all purchases</SpaLink>
      </p>
    </div>
  )
}
