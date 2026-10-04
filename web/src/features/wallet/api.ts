import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { refusalText } from './format'
import type {
  AccessView,
  Allowance,
  AllowanceBody,
  FinanceAccessList,
  FinancePurchase,
  Merchant,
  MerchantStatusBody,
  PurchaseFilters,
  WalletNotice,
  WalletOverview,
  WalletState,
} from './types'

export const PURCHASE_LIMIT = 500
export const CSV_LIMIT = 1000
export const NOTICE_LIMIT = 200

export type NoticeCursor = { before: string; id: string }
const PURCHASES_PATH = '/api/v1/wallet/finance/purchases'
export const ACCESS_LIMIT = 100

type Result<T> = Promise<{ data?: T; error?: unknown; response: Response }>

async function call<T>(p: Result<T>): Promise<T> {
  const { data, error, response } = await p
  if (error !== undefined || !response.ok) {
    throw new ApiError(refusalText(error, response.status), response.status)
  }
  return data as T
}

function dayAfter(date: string): string {
  const day = new Date(`${date}T00:00:00Z`)
  day.setUTCDate(day.getUTCDate() + 1)
  return day.toISOString().slice(0, 10)
}

export function purchaseQuery(filters: PurchaseFilters, limit: number = PURCHASE_LIMIT) {
  const query: Record<string, string | number> = {}
  for (const key of ['user_id', 'agent_id', 'merchant_id', 'mandate_id', 'state'] as const) {
    const value = filters[key].trim()
    if (value) query[key] = value
  }
  if (filters.since) query.since = `${filters.since}T00:00:00Z`
  if (filters.to) query.until = `${dayAfter(filters.to)}T00:00:00Z`
  query.limit = limit
  return query
}

export function purchasesCsvUrl(filters: PurchaseFilters): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(purchaseQuery(filters, CSV_LIMIT)))
    params.set(key, String(value))
  params.set('format', 'csv')
  return `${PURCHASES_PATH}?${params.toString()}`
}

export function walletApi(api: ApiClient) {
  return {
    overview: (): Promise<WalletOverview> => call(api.GET('/api/v1/wallet/overview')),
    purchases: (filters: PurchaseFilters): Promise<FinancePurchase[]> =>
      call(api.GET(PURCHASES_PATH, { params: { query: purchaseQuery(filters) } })),
    merchants: (): Promise<Merchant[]> => call(api.GET('/api/v1/wallet/merchants')),
    setMerchantStatus: (merchant_id: string, body: MerchantStatusBody): Promise<Merchant> =>
      call(
        api.PATCH('/api/v1/wallet/merchants/{merchant_id}', {
          params: { path: { merchant_id } },
          body,
        }),
      ),
    allowances: (): Promise<Allowance[]> => call(api.GET('/api/v1/wallet/allowances')),
    setAllowance: (user_id: string, body: AllowanceBody): Promise<Allowance> =>
      call(
        api.PUT('/api/v1/wallet/allowances/{user_id}', {
          params: { path: { user_id } },
          body,
        }),
      ),
    notices: async (kind: string, cursor?: NoticeCursor): Promise<WalletNotice[]> => {
      const query = {
        limit: NOTICE_LIMIT,
        ...(kind ? { kind } : {}),
        ...(cursor ? { before: cursor.before, before_id: cursor.id } : {}),
      }
      const body = await call(api.GET('/api/v1/wallet/notices', { params: { query } }))
      return body.notices
    },
    accesses: (offset = 0): Promise<FinanceAccessList> =>
      call(
        api.GET('/api/v1/wallet/finance/access', {
          params: { query: { limit: ACCESS_LIMIT, offset } },
        }),
      ),
    revokeAccess: (access_id: string, reason: string): Promise<AccessView> =>
      call(
        api.PUT('/api/v1/wallet/finance/access/{access_id}/revocation', {
          params: { path: { access_id } },
          body: { reason },
        }),
      ),
    narrowAccess: (access_id: string, sharing: string[]): Promise<AccessView> =>
      call(
        api.PUT('/api/v1/wallet/finance/access/{access_id}/sharing', {
          params: { path: { access_id } },
          body: { sharing },
        }),
      ),
    unlockAccess: (access_id: string): Promise<void> =>
      call(
        api.DELETE('/api/v1/wallet/finance/access/{access_id}/sharing-lock', {
          params: { path: { access_id } },
        }),
      ),
    reprovisionAccess: (access_id: string): Promise<AccessView> =>
      call(
        api.POST('/api/v1/wallet/finance/access/{access_id}/provisioning', {
          params: { path: { access_id } },
        }),
      ),
    freeze: (): Promise<WalletState> => call(api.POST('/api/v1/wallet/freeze')),
    unfreeze: (): Promise<WalletState> => call(api.POST('/api/v1/wallet/unfreeze')),
    resumeScan: (): Promise<WalletState> =>
      call(api.POST('/api/v1/wallet/resume-scan', { body: {} })),
  }
}

export type WalletApi = ReturnType<typeof walletApi>

export const WALLET_KEYS = {
  overview: ['wallet', 'overview'] as const,
  purchases: (filters: PurchaseFilters) => ['wallet', 'purchases', filters] as const,
  merchants: ['wallet', 'merchants'] as const,
  allowances: ['wallet', 'allowances'] as const,
  notices: (kind: string) => ['wallet', 'notices', kind] as const,
  accesses: ['wallet', 'accesses'] as const,
}
