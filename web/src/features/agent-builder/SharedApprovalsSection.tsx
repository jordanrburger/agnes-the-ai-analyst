import { BuilderSection } from '../../patterns/BuilderShell'
import type { autonomyApi } from '../agent-settings/autonomyApi'
import { MyApprovalLevel } from './MyApprovalLevel'
import type { SectionChrome } from './SectionLoadFailure'

export function SharedApprovalsSection({
  chrome,
  agentId,
  client,
}: {
  chrome: SectionChrome
  agentId: string
  client: ReturnType<typeof autonomyApi>
}) {
  return (
    <BuilderSection {...chrome} title="Your approvals" note="what it may do without asking you">
      <MyApprovalLevel agentId={agentId} client={client} owner={false} />
    </BuilderSection>
  )
}
