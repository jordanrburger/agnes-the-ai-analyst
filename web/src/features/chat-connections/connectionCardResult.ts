import { SERVERS, bareName } from '../chat/artifactResult'
import type { ToolPart } from '../chat/model'
import { unwrapped } from '../chat/toolText'
import type { ConnectionCard } from './api'

const KINDS: ReadonlySet<string> = new Set([
  'connect',
  'attach',
  'ready',
  'not_in_agent',
  'request_access',
  'requested',
  'setup_needed',
  'not_registered',
])

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null)

const isKind = (value: unknown): value is ConnectionCard['kind'] =>
  typeof value === 'string' && KINDS.has(value)

export const connectionCardOf = (part: ToolPart): ConnectionCard | null => {
  if (part.state !== 'output-available' || part.result === undefined) return null
  if (!SERVERS.some((prefix) => part.tool.startsWith(prefix))) return null
  if (bareName(part.tool) !== 'connection_offer') return null
  const out = unwrapped(part.result)
  if (!isRecord(out) || !isRecord(out.connection_card)) return null
  const card = out.connection_card
  const name = text(card.name)
  const sessionId = text(card.session_id)
  if (!isKind(card.kind) || !name || !sessionId) return null
  return {
    kind: card.kind,
    name,
    session_id: sessionId,
    source_id: text(card.source_id),
    agent_id: text(card.agent_id),
    agent_name: text(card.agent_name),
    href: text(card.href),
    logo: text(card.logo),
    attach: card.attach === true,
    redirect: card.redirect === true,
    oauth_setup_href: text(card.oauth_setup_href),
    admin: card.admin === true,
    owner: card.owner === true,
  }
}
