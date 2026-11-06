import { SidePanelSection, StatusMark, Timestamp } from '../../patterns'
import type { HandoffChain, HandoffsApi } from './api'
import { HandoffChainLine } from './HandoffChainLine'
import { chainMark } from './chainStatus'

export const HandoffChainSection = ({ chain, api }: { chain: HandoffChain; api: HandoffsApi }) => (
  <SidePanelSection
    title={chain.steps[0]?.goal ?? 'Handed-off work'}
    description={<HandoffChainLine chain={chain} api={api} />}
  >
    <ul className="tw:flex tw:flex-col tw:gap-2">
      {chain.steps.map((step) => {
        const mark = chainMark(step.status)
        return (
          <li key={step.handoff_id} className="tw:flex tw:flex-col tw:gap-1">
            <span>
              {step.from_agent} → {step.to_agent}: {step.goal}
            </span>
            <span className="tw:flex tw:items-center tw:gap-2">
              <StatusMark tone={mark.tone} label={mark.label} quiet />
              {step.created_at && <Timestamp value={step.created_at} />}
            </span>
          </li>
        )
      })}
    </ul>
  </SidePanelSection>
)
