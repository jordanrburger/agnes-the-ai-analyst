import type { JsonValue } from '../../api/chatFrames'
import { SERVERS, bareName } from './artifactResult'
import type { ToolPart } from './model'
import { unwrapped } from './toolText'

const TOOLS = new Set([
  'agent_settings_update',
  'agent_settings_undo',
  'my_settings_update',
  'my_settings_undo',
  'my_schedule_set',
  'my_schedule_delete',
])

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export const settingsChangeOf = (part: ToolPart): string | null => {
  if (part.state !== 'output-available' || part.result === undefined) return null
  if (!SERVERS.some((prefix) => part.tool.startsWith(prefix))) return null
  if (!TOOLS.has(bareName(part.tool))) return null
  const out: JsonValue = unwrapped(part.result)
  if (!isRecord(out) || out.confirm_in_chat !== true || !Array.isArray(out.changes)) return null
  return typeof out.id === 'string' && out.id ? out.id : null
}

const FENCE = /```settings_change[ \t]*\r?\n([\s\S]*?)```/gi

export const settingsChangeIdsOf = (markdown: string): string[] =>
  [...markdown.matchAll(FENCE)].flatMap((match) =>
    (match[1] ?? '')
      .split('\n')
      .map((line) => line.trim())
      .filter((line) => /^[0-9a-f-]{36}$/i.test(line)),
  )

export const templateAppliedOf = (part: ToolPart): string | null => {
  if (part.state !== 'output-available' || part.result === undefined) return null
  if (!SERVERS.some((prefix) => part.tool.startsWith(prefix))) return null
  if (bareName(part.tool) !== 'agent_template_apply') return null
  const out: JsonValue = unwrapped(part.result)
  if (!isRecord(out) || !Array.isArray(out.applied) || out.applied.length === 0) return null
  return typeof out.agent_id === 'string' && out.agent_id ? out.agent_id : null
}

export const withdrawnChangeOf = (part: ToolPart): string | null => {
  if (part.state !== 'output-available' || part.result === undefined) return null
  if (!SERVERS.some((prefix) => part.tool.startsWith(prefix))) return null
  if (bareName(part.tool) !== 'agent_settings_withdraw') return null
  const out: JsonValue = unwrapped(part.result)
  if (!isRecord(out) || out.status !== 'withdrawn') return null
  return typeof out.id === 'string' && out.id ? out.id : null
}
