import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { refusalText } from './format'
import type {
  Allowance,
  AllowanceBody,
  FinancePurchase,
  Merchant,
  MerchantStatusBody,
  PurchaseFilters,
  WalletNotice,
  WalletNoticesResponse,
  WalletOverview,
  WalletState,
} from './types'

export const PURCHASE_LIMIT = 500
export const NOTICE_LIMIT = 200
const PURCHASES_PATH = '/api/v1/wallet/finance/purchases'

type Result<T> = Promise<{ data?: T; error?: unknown; response: Response }>

type UntypedGet = <T>(path: string, init?: { params?: { query?: object } }) => Result<T>

async function call<T>(p: Result<T>): Promise<T> {
  const { data, error, response } = await p
  if (error !== undefined || !response.ok) {
    throw new ApiError(refusalText(error, response.status), response.status)
  }
  return data as T
}

export function purchaseQuery(filters: PurchaseFilters) {
  const query: Record<string, string | number> = {}
  for (const key of ['user_id', 'agent_id', 'merchant_id', 'mandate_id', 'state'] as const) {
    const value = filters[key].trim()
    if (value) query[key] = value
  }
  if (filters.since) query.since = `${filters.since}T00:00:00Z`
  query.limit = PURCHASE_LIMIT
  return query
}

export function purchasesCsvUrl(filters: PurchaseFilters): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(purchaseQuery(filters))) params.set(key, String(value))
  params.set('format', 'csv')
  return `${PURCHASES_PATH}?${params.toString()}`
}

export function walletApi(api: ApiClient) {
  const untypedGet = api.GET as unknown as UntypedGet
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
    notices: async (): Promise<WalletNotice[]> => {
      const body = await call(
        untypedGet<WalletNoticesResponse>('/api/v1/wallet/notices', {
          params: { query: { limit: NOTICE_LIMIT } },
        }),
      )
      return [...(body.notices ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at))
    },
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
  notices: ['wallet', 'notices'] as const,
}
