import { agentHref } from '../../chrome/history/model'
import { SERVERS, bareName } from './artifactResult'
import type { ToolPart } from './model'
import { unwrapped } from './toolText'

export interface CreatedAgentResult {
  agentId: string
  name: string
  conversationId: string
  href: string
  undoAvailable: boolean
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export const createdAgentOf = (part: ToolPart): CreatedAgentResult | null => {
  if (part.state !== 'output-available' || part.result === undefined) return null
  if (!SERVERS.some((prefix) => part.tool.startsWith(prefix))) return null
  if (bareName(part.tool) !== 'create_agent_from_conversation') return null
  const out = unwrapped(part.result)
  if (!isRecord(out)) return null
  if (
    typeof out.agent_id !== 'string' ||
    !out.agent_id ||
    typeof out.name !== 'string' ||
    !out.name.trim() ||
    typeof out.conversation_id !== 'string' ||
    !out.conversation_id ||
    typeof out.created !== 'boolean'
  )
    return null
  if (out.url !== `/chat?session=${encodeURIComponent(out.conversation_id)}`) return null
  return {
    agentId: out.agent_id,
    name: out.name,
    conversationId: out.conversation_id,
    href: agentHref(out.agent_id),
    undoAvailable: out.undo_available === true,
  }
}
