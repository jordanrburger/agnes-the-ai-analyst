import { FactList, type QueryLike } from '../../../patterns'
import { SectionCard } from '../../../patterns/SectionCard'
import type { WalletOverview } from '../api/overview'
import { OverviewState } from '../overview/OverviewPanel'
import { StatusBadge } from '../shell/StatusBadge'
import { PersonName, utcText } from '../ui'

const FREEZE_EFFECT =
  'While the wallet is frozen, every new Wallet Purchase is refused for every user and agent. Purchases already signed still settle on chain. Use Freeze wallet or Unfreeze wallet at the top of the page.'

export function SecurityPanel({ overview }: { overview: QueryLike<WalletOverview> }) {
  if (!overview.data) return <OverviewState overview={overview} />
  const o = overview.data
  return (
    <SectionCard id="security" title="Freeze the wallet">
      <FactList
        facts={[
          { label: 'Status', value: <StatusBadge value={o.status} /> },
          { label: 'Changed by', value: <PersonName person={o.status_changed_by} /> },
          {
            label: 'Changed at',
            value: (o.status_changed_at && utcText(o.status_changed_at)) || 'Not recorded',
          },
          { label: 'Reason', value: o.status_reason || 'None given' },
        ]}
      />
      <p>{FREEZE_EFFECT}</p>
    </SectionCard>
  )
}
