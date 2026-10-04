import type { components } from '../../api/schema'

export type WalletOverview = components['schemas']['WalletOverview']
export type WalletState = components['schemas']['WalletState']
export type FinancePurchase = components['schemas']['FinancePurchaseView']
export type MerchantStatusBody = components['schemas']['MerchantStatusBody']
export type Allowance = components['schemas']['AllowanceView']
export type AllowanceBody = components['schemas']['AllowanceBody']

export type Merchant = components['schemas']['MerchantView']

export type WalletNotice = components['schemas']['WalletNoticeView']
export type WalletNoticesResponse = components['schemas']['WalletNotices']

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

export type WalletTab =
  'overview' | 'purchases' | 'merchants' | 'allowances' | 'notices' | 'security'

export type Toast = (text: string, kind?: 'success' | 'error' | '') => void
