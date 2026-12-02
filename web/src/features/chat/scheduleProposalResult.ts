import type { JsonValue } from '../../api/chatFrames'
import { SERVERS, bareName } from './artifactResult'
import type { ToolPart } from './model'
import { unwrapped } from './toolText'

export interface ScheduleProposalRef {
  id: string
  confirmUrl: string | null
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export const scheduleProposalOf = (part: ToolPart): ScheduleProposalRef | null => {
  if (part.state !== 'output-available' || part.result === undefined) return null
  if (!SERVERS.some((prefix) => part.tool.startsWith(prefix))) return null
  if (bareName(part.tool) !== 'agent_schedule_propose') return null
  const out: JsonValue = unwrapped(part.result)
  if (!isRecord(out) || out.confirm_in_chat !== true) return null
  if (out.status !== 'proposed' && out.status !== 'applied') return null
  if (typeof out.proposal_id !== 'string' || !out.proposal_id) return null
  return {
    id: out.proposal_id,
    confirmUrl: typeof out.confirm_url === 'string' && out.confirm_url ? out.confirm_url : null,
  }
}
