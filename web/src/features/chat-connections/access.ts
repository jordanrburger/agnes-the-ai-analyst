import { isRecipient, type AgentIndexRow } from '../agents-list/model'

export const canAddConnection = (agent: AgentIndexRow | null | undefined): boolean =>
  agent != null &&
  !agent.is_default &&
  !isRecipient(agent) &&
  agent.mine &&
  agent.ownership.kind === 'mine' &&
  agent.editable
