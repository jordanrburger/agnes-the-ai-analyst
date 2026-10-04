import type { ReactNode } from 'react'
import type { PageHeaderProps } from '../../../patterns'
import type { WalletOverview } from '../api/overview'
import type { WalletSection } from './nav'
import { WalletStatusLine } from './WalletStatusLine'

const SUBTITLES: Record<WalletSection, string> = {
  overview: 'Balance and spend of the wallet your agents pay from.',
  purchases: 'Every Wallet Purchase, who funded it, which agent made it and what it cost.',
  reconciliation: 'The ledger compared with the chain, period by period.',
  allowances: 'Spending Allowances: how much each person’s agents may spend.',
  mandates: 'Spending Mandates people gave their agents.',
  merchants: 'Merchants your agents paid, with their limits and status.',
  access: 'Purchased Access agents bought from merchants, and who may call it.',
  notices: 'Wallet Notices about balance, reconciliation, allowances and merchants.',
  settings: 'Freeze the wallet and the controls that keep it safe.',
}

export function walletHeader(
  section: WalletSection,
  overview?: WalletOverview,
  actions?: ReactNode,
): PageHeaderProps {
  return {
    eyebrow: 'Finance',
    title: 'Agent Wallet',
    subtitle: (
      <>
        {SUBTITLES[section]}
        {overview && <WalletStatusLine overview={overview} />}
      </>
    ),
    actions,
  }
}
