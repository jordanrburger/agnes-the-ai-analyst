import type { components } from '../../../api/schema'
import { serverSearchTerm } from '../../../patterns/listState'
import { isPlainDate, type PurchaseSearch } from '../purchases/search'
import { call, type ApiClient } from './client'

export type FinancePurchase = components['schemas']['FinancePurchaseView']
export type FinancePurchasePage = components['schemas']['FinancePurchasePage']
export type PaymentState = FinancePurchase['payment_state']
export type DeliveryOutcome = FinancePurchase['delivery_outcome']
export type PurchaseSort = FinancePurchasePage['sort']
export type PurchaseOrder = FinancePurchasePage['order']

export const PURCHASE_LIMIT = 200

const PURCHASES_PATH = '/api/v1/wallet/finance/purchases'

function dayAfter(date: string): string {
  const day = new Date(`${date}T00:00:00Z`)
  day.setUTCDate(day.getUTCDate() + 1)
  return day.toISOString().slice(0, 10)
}

export interface PurchaseQuery {
  user_id?: string
  agent_id?: string
  merchant_id?: string
  mandate_id?: string
  state?: PaymentState[]
  since?: string
  until?: string
  q?: string
  sort: PurchaseSort
  order: PurchaseOrder
}

export function purchaseQuery(search: PurchaseSearch): PurchaseQuery {
  const query: PurchaseQuery = {
    sort: search.sort ?? 'reserved_at',
    order: search.order ?? 'desc',
  }
  if (search.user) query.user_id = search.user
  if (search.agent) query.agent_id = search.agent
  if (search.merchant) query.merchant_id = search.merchant
  if (search.mandate) query.mandate_id = search.mandate
  const q = serverSearchTerm(search.q)
  if (q) query.q = q
  if (search.state && search.state.length > 0) query.state = search.state
  if (search.since)
    query.since = isPlainDate(search.since) ? `${search.since}T00:00:00Z` : search.since
  if (search.until)
    query.until = isPlainDate(search.until) ? `${dayAfter(search.until)}T00:00:00Z` : search.until
  return query
}

export function purchasesCsvUrl(search: PurchaseSearch): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(purchaseQuery(search)))
    for (const item of Array.isArray(value) ? value : [value]) params.append(key, String(item))
  params.set('format', 'csv')
  return `${PURCHASES_PATH}?${params.toString()}`
}

export const purchasesKeys = {
  all: ['wallet', 'purchases'] as const,
  list: (search: PurchaseSearch) => ['wallet', 'purchases', purchaseQuery(search)] as const,
  page: (search: PurchaseSearch) =>
    ['wallet', 'purchases', 'first-page', purchaseQuery(search)] as const,
}

export function purchasesApi(api: ApiClient) {
  return {
    list: (search: PurchaseSearch, cursor: string | null = null): Promise<FinancePurchasePage> =>
      call(
        api.GET(PURCHASES_PATH, {
          params: {
            query: {
              ...purchaseQuery(search),
              ...(cursor ? { cursor } : {}),
              limit: PURCHASE_LIMIT,
            },
          },
        }),
      ),
  }
}

export type PurchasesApi = ReturnType<typeof purchasesApi>
