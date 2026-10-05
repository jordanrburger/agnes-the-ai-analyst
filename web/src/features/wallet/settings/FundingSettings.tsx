import { SectionCard } from '../../../patterns/SectionCard'
import type { WalletOverview } from '../api/overview'
import { FundingGuidance } from '../overview/FundingGuidance'

export function FundingSettings({ overview }: { overview: WalletOverview }) {
  return (
    <SectionCard id="funding" title="Funding">
      <FundingGuidance {...overview} />
    </SectionCard>
  )
}
