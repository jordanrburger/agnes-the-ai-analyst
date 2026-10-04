import { useCallback } from 'react'
import { ExclusiveFacetFilter, type ExclusiveFacet, type QueryLike } from '../../patterns'
import { AccessPanel } from './AccessPanel'
import type { WalletApi } from './api'
import { AllowancesPanel } from './AllowancesPanel'
import { MerchantsPanel } from './MerchantsPanel'
import { NoticesPanel } from './NoticesPanel'
import { OverviewPanel } from './OverviewPanel'
import { PurchasesPanel } from './PurchasesPanel'
import { SecurityPanel } from './SecurityPanel'
import type { Toast, WalletOverview, WalletTab } from './types'

export const WALLET_PANEL_ID = 'wallet-panel'

const TAB_LABELS: Record<WalletTab, string> = {
  overview: 'Overview',
  purchases: 'Purchases',
  merchants: 'Merchants',
  allowances: 'Allowances',
  access: 'Access',
  notices: 'Notices',
  security: 'Security',
}

const TABS: ExclusiveFacet = {
  key: 'wallet-section',
  label: 'Wallet sections',
  defaultValue: 'overview',
  options: (Object.keys(TAB_LABELS) as WalletTab[]).map((value) => ({
    value,
    label: TAB_LABELS[value],
  })),
}

export function WalletTabs({
  value,
  onChange,
}: {
  value: WalletTab
  onChange: (tab: WalletTab) => void
}) {
  const change = useCallback((next: string) => onChange(next as WalletTab), [onChange])
  return (
    <div className="tw:mb-4">
      <ExclusiveFacetFilter
        facet={TABS}
        value={value}
        onChange={change}
        controls={WALLET_PANEL_ID}
      />
    </div>
  )
}

export function WalletPanel({
  tab,
  client,
  overview,
  toast,
}: {
  tab: WalletTab
  client: WalletApi
  overview: QueryLike<WalletOverview>
  toast: Toast
}) {
  return (
    <section id={WALLET_PANEL_ID} aria-label={TAB_LABELS[tab]}>
      {tab === 'overview' && <OverviewPanel overview={overview} toast={toast} />}
      {tab === 'purchases' && <PurchasesPanel client={client} />}
      {tab === 'merchants' && <MerchantsPanel client={client} toast={toast} />}
      {tab === 'allowances' && <AllowancesPanel client={client} toast={toast} />}
      {tab === 'access' && <AccessPanel client={client} toast={toast} />}
      {tab === 'notices' && <NoticesPanel client={client} />}
      {tab === 'security' && <SecurityPanel client={client} overview={overview} toast={toast} />}
    </section>
  )
}
