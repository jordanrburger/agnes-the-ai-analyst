import type { components } from '../../api/schema'

export type WalletOverview = components['schemas']['WalletOverview']
export type WalletState = components['schemas']['WalletState']
export type FinancePurchase = components['schemas']['FinancePurchaseView']
export type MerchantStatusBody = components['schemas']['MerchantStatusBody']
export type Allowance = components['schemas']['AllowanceView']
export type AllowanceBody = components['schemas']['AllowanceBody']

export type Merchant = components['schemas']['MerchantView'] & {
  spent_today_usd?: string | null
  spent_month_usd?: string | null
  outstanding_usd?: string | null
}

export interface WalletNotice {
  id: string
  kind: string
  title: string
  message: string
  created_at: string
  delivered_at: string | null
}

export interface WalletNoticesResponse {
  notices: WalletNotice[]
}

export interface PurchaseFilters {
  user_id: string
  agent_id: string
  merchant_id: string
  mandate_id: string
  state: string
  since: string
}

export const EMPTY_FILTERS: PurchaseFilters = {
  user_id: '',
  agent_id: '',
  merchant_id: '',
  mandate_id: '',
  state: '',
  since: '',
}

export type WalletTab =
  'overview' | 'purchases' | 'merchants' | 'allowances' | 'notices' | 'security'

export type Toast = (text: string, kind?: 'success' | 'error' | '') => void
