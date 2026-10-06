export type WalletSection =
  | 'overview'
  | 'purchases'
  | 'reconciliation'
  | 'allowances'
  | 'mandates'
  | 'merchants'
  | 'access'
  | 'notices'
  | 'settings'

export interface WalletSectionLink {
  id: WalletSection
  label: string
  path: string
}

export const WALLET_SECTIONS: readonly WalletSectionLink[] = [
  { id: 'overview', label: 'Overview', path: '/wallet' },
  { id: 'purchases', label: 'Purchases', path: '/wallet/purchases' },
  { id: 'reconciliation', label: 'Reconciliation', path: '/wallet/reconciliation' },
  { id: 'allowances', label: 'Allowances', path: '/wallet/allowances' },
  { id: 'mandates', label: 'Mandates', path: '/wallet/mandates' },
  { id: 'merchants', label: 'Merchants', path: '/wallet/merchants' },
  { id: 'access', label: 'Access', path: '/wallet/access' },
  { id: 'notices', label: 'Notices', path: '/wallet/notices' },
  { id: 'settings', label: 'Settings', path: '/wallet/settings' },
]
