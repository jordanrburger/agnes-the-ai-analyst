import { AppLink } from '../../../patterns/AppLink'
import { Button } from '@keboola/design'
import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { useMemo, useState, type ReactNode } from 'react'
import { IndexSection } from '../../../patterns'
import type { FundingUsersApi } from '../api/fundingUsers'
import { merchantsKeys, type MerchantsApi } from '../api/merchants'
import {
  purchasesCsvUrl,
  purchasesKeys,
  type FinancePurchase,
  type PurchaseSort,
  type PurchasesApi,
} from '../api/purchases'
import { errorText } from '../format'
import { AsOf, agentLabel, personLabel } from '../ui'
import { nextOrder, purchaseColumns, purchaseHref, type SortState } from './columns'
import { PurchaseFilters, type FilterNames } from './PurchaseFilters'
import { DEFAULT_ORDER, DEFAULT_SORT, type PurchaseIdKey, type PurchaseSearch } from './search'
import { pluralWord } from '../../../patterns/pluralize'
import { useUrlSearchTerm } from '../../../patterns/listState'

export interface PurchasesPanelProps {
  client: PurchasesApi
  fundingUsers: FundingUsersApi
  merchants: MerchantsApi
  search: PurchaseSearch
  onSearch: (search: PurchaseSearch) => void
  assist?: ReactNode
}

function namesFromRows(rows: FinancePurchase[]): FilterNames {
  const names: Required<FilterNames> = { user: {}, agent: {}, merchant: {}, mandate: {} }
  for (const p of rows) {
    names.user[p.funding_user.id] = personLabel(p.funding_user)
    names.agent[p.agent.id] = agentLabel(p.agent)
    if (p.merchant)
      names.merchant[p.merchant.id] = p.merchant.display_name || p.merchant.origin || p.merchant.id
  }
  return names
}

function totalText(total: number): string {
  return `${total} matching ${pluralWord(total, 'purchase')}`
}

export function PurchasesPanel({
  client,
  fundingUsers,
  merchants,
  search,
  onSearch,
  assist,
}: PurchasesPanelProps) {
  const router = useRouter()
  const [picked, setPicked] = useState<FilterNames>({})
  const { term, setTerm } = useUrlSearchTerm('q', { search })
  const purchases = useInfiniteQuery({
    queryKey: purchasesKeys.list(search),
    queryFn: ({ pageParam }) => client.list(search, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => (last.last_page ? undefined : (last.next_cursor ?? undefined)),
  })
  const merchantList = useQuery({ queryKey: merchantsKeys.all, queryFn: () => merchants.list() })
  const pages = useMemo(() => purchases.data?.pages ?? [], [purchases.data])
  const rows = useMemo(() => pages.flatMap((page) => page.purchases), [pages])
  const first = pages[0]
  const last = pages[pages.length - 1]

  const names = useMemo(() => {
    const fromRows = namesFromRows(rows)
    const fromMerchants: Record<string, string> = {}
    for (const m of merchantList.data ?? [])
      fromMerchants[m.id] = m.display_name || m.origin || m.id
    const merged: FilterNames = {}
    for (const key of ['user', 'agent', 'merchant', 'mandate'] as const)
      merged[key] = {
        ...fromRows[key],
        ...(key === 'merchant' ? fromMerchants : {}),
        ...picked[key],
      }
    return merged
  }, [rows, merchantList.data, picked])

  const onName = (key: PurchaseIdKey, id: string, name: string) =>
    setPicked((current) => ({ ...current, [key]: { ...current[key], [id]: name } }))

  const sortState: SortState = {
    sort: search.sort ?? DEFAULT_SORT,
    order: search.order ?? DEFAULT_ORDER,
    onSort: (sort: PurchaseSort) =>
      onSearch({ ...search, sort, order: nextOrder(sort, sortState) }),
  }
  const columns = purchaseColumns(sortState)

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <PurchaseFilters
        search={search}
        onChange={onSearch}
        names={names}
        onName={onName}
        fundingUsers={fundingUsers}
        merchants={merchantList.data}
      />
      <IndexSection
        title="Purchases"
        search={{
          label: 'Search purchases',
          placeholder: 'Merchant, purpose, agent or person…',
          value: term,
          onChange: setTerm,
          server: true,
        }}
        meta={
          first ? (
            <span className="tw:inline-flex tw:flex-wrap tw:gap-2">
              <span>{totalText(first.total)}</span>
              <AsOf at={first.as_of} />
            </span>
          ) : undefined
        }
        actions={
          <div className="tw:flex tw:items-center tw:gap-2">
            {assist}
            <Button asChild variant="secondary" size="small">
              <AppLink href={purchasesCsvUrl(search)} download>
                Download CSV
              </AppLink>
            </Button>
          </div>
        }
        query={{
          data: purchases.data ? rows : undefined,
          isPending: purchases.isPending,
          isError: purchases.isError,
          error: purchases.error,
        }}
        body={{
          columns,
          rowKey: (p) => p.id,
          onRowActivate: (p) => void router.navigate({ href: purchaseHref(p.id) }),
          messages: {
            loading: 'Loading purchases…',
            empty: 'No purchases match these filters.',
            failed: purchases.error
              ? 'Failed to load purchases: ' + errorText(purchases.error)
              : undefined,
          },
          footer:
            rows.length > 0 ? (
              <div className="tw:flex tw:items-center tw:gap-3 tw:py-3">
                {purchases.hasNextPage ? (
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    disabled={purchases.isFetchingNextPage}
                    onClick={() => void purchases.fetchNextPage()}
                  >
                    {purchases.isFetchingNextPage ? 'Loading…' : 'Load more'}
                  </Button>
                ) : (
                  last?.last_page && (
                    <span className="tw:text-muted-foreground" role="status">
                      All loaded
                    </span>
                  )
                )}
                {purchases.isFetchNextPageError && (
                  <span role="alert" className="tw:text-destructive">
                    Failed to load more purchases: {errorText(purchases.error)}
                  </span>
                )}
              </div>
            ) : undefined,
        }}
      />
    </div>
  )
}
