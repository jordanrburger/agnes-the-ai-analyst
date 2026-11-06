import { ListRow, momentText, SidePanelSection, StatusMark } from '../../patterns'
import type { HandoffChain, HandoffsApi } from './api'
import { HandoffChainLine } from './HandoffChainLine'
import { chainMark } from './chainStatus'

export const HandoffChainSection = ({ chain, api }: { chain: HandoffChain; api: HandoffsApi }) => (
  <SidePanelSection
    title={chain.steps[0]?.goal ?? 'Handed-off work'}
    description={<HandoffChainLine chain={chain} api={api} quiet />}
  >
    <ul aria-label="Steps of this chain">
      {chain.steps.map((step) => {
        const mark = chainMark(step.status)
        return (
          <li key={step.handoff_id}>
            <ListRow
              interactive={false}
              title={`${step.from_agent} → ${step.to_agent}: ${step.goal}`}
              mark={<StatusMark tone={mark.tone} label={mark.label} quiet />}
              meta={step.created_at ? momentText(step.created_at) : undefined}
            />
          </li>
        )
      })}
    </ul>
  </SidePanelSection>
)
