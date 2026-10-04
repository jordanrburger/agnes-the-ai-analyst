import type { components } from '../../../api/schema'
import { call, type ApiClient } from './client'

export type FinancePurchase = components['schemas']['FinancePurchaseView']
export type FinancePurchasePage = components['schemas']['FinancePurchasePage']
export type PaymentState = FinancePurchase['payment_state']

export interface PurchaseFilters {
  user_id: string
  agent_id: string
  merchant_id: string
  mandate_id: string
  state: string
  since: string
  to: string
}

export const EMPTY_FILTERS: PurchaseFilters = {
  user_id: '',
  agent_id: '',
  merchant_id: '',
  mandate_id: '',
  state: '',
  since: '',
  to: '',
}

export const PURCHASE_LIMIT = 200

const PURCHASES_PATH = '/api/v1/wallet/finance/purchases'

function dayAfter(date: string): string {
  const day = new Date(`${date}T00:00:00Z`)
  day.setUTCDate(day.getUTCDate() + 1)
  return day.toISOString().slice(0, 10)
}

export function purchaseQuery(filters: PurchaseFilters, limit?: number) {
  const query: Record<string, string | number | PaymentState[]> = {}
  for (const key of ['user_id', 'agent_id', 'merchant_id', 'mandate_id'] as const) {
    const value = filters[key].trim()
    if (value) query[key] = value
  }
  if (filters.state) query.state = [filters.state as PaymentState]
  if (filters.since) query.since = `${filters.since}T00:00:00Z`
  if (filters.to) query.until = `${dayAfter(filters.to)}T00:00:00Z`
  if (limit !== undefined) query.limit = limit
  return query
}

export function purchasesCsvUrl(filters: PurchaseFilters): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(purchaseQuery(filters)))
    for (const item of Array.isArray(value) ? value : [value]) params.append(key, String(item))
  params.set('format', 'csv')
  return `${PURCHASES_PATH}?${params.toString()}`
}

export const purchasesKeys = {
  all: ['wallet', 'purchases'] as const,
  list: (filters: PurchaseFilters) => ['wallet', 'purchases', filters] as const,
}

export function purchasesApi(api: ApiClient) {
  return {
    list: (filters: PurchaseFilters): Promise<FinancePurchasePage> =>
      call(
        api.GET(PURCHASES_PATH, {
          params: { query: purchaseQuery(filters, PURCHASE_LIMIT) },
        }),
      ),
  }
}

export type PurchasesApi = ReturnType<typeof purchasesApi>
