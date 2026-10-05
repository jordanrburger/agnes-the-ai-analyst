import { Link } from '@tanstack/react-router'
import { FactList } from '../../../patterns'
import { SectionCard } from '../../../patterns/SectionCard'
import type { WalletOverview } from '../api/overview'
import { StatusBadge } from '../shell/StatusBadge'
import { PersonName, utcText } from '../ui'

const FREEZE_EFFECT =
  'While the wallet is frozen, every new Wallet Purchase is refused for every user and agent. Purchases already signed still settle on chain. Use Freeze wallet or Unfreeze wallet at the top of the page.'

export function SecurityPanel({ overview }: { overview: WalletOverview }) {
  const hasHistory = Boolean(overview.status_changed_by || overview.status_changed_at)
  const history = hasHistory
    ? [
        { label: 'Changed by', value: <PersonName person={overview.status_changed_by} /> },
        {
          label: 'Changed at',
          value:
            (overview.status_changed_at && utcText(overview.status_changed_at)) || 'Not recorded',
        },
        { label: 'Reason', value: overview.status_reason || 'None given' },
      ]
    : []
  return (
    <SectionCard id="security" title="Freeze the wallet">
      <div className="tw:flex tw:flex-col tw:gap-3">
        <FactList
          facts={[{ label: 'Status', value: <StatusBadge value={overview.status} /> }, ...history]}
        />
        {!hasHistory && <p className="tw:m-0">No freeze history recorded</p>}
        <p className="tw:m-0">{FREEZE_EFFECT}</p>
        <p className="tw:m-0">
          To stop one person or one agent instead, freeze their allowance on{' '}
          <Link to="/wallet/allowances">Allowances</Link> or revoke a Spending Mandate on{' '}
          <Link to="/wallet/mandates">Mandates</Link>.
        </p>
      </div>
    </SectionCard>
  )
}
