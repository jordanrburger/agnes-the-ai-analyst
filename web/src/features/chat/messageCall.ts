import { bareName } from './artifactResult'
import type { MessagePart, ToolPart } from './model'
import { unwrapped } from './toolText'

const MESSAGE_TOOL = 'message_agent'

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export const messageCallOutcome = (part: ToolPart): Record<string, unknown> | null => {
  if (part.result === undefined) return null
  const out = unwrapped(part.result)
  return isRecord(out) ? out : null
}

export const isMessageCall = (part: MessagePart): part is ToolPart => {
  if (part.type !== 'tool' || bareName(part.tool) !== MESSAGE_TOOL) return false
  if (part.state === 'output-error' || part.stopped) return false
  return part.state !== 'output-available' || messageCallOutcome(part)?.status === 'sent'
}
