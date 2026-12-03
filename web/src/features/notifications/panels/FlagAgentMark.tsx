import { AgentAvatar } from '../../../patterns/AgentAvatar'
import type { AgentFlag } from './agentFlagModel'

/** Who raised a flag, drawn as that agent's own avatar, so it reads as an agent rather than a colleague. */
export function FlagAgentMark({ agent, size = 28 }: { agent: AgentFlag['agent']; size?: number }) {
  return <AgentAvatar seed={agent.id} size={size} kind="named" look={agent.avatar ?? undefined} />
}
