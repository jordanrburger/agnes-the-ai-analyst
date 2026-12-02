import { SERVERS, bareName } from '../chat/artifactResult'
import type { ToolPart } from '../chat/model'
import { unwrapped } from '../chat/toolText'
import type { AppSecretCard, OfferedSecret, SecretCard } from './api'

const KINDS: ReadonlySet<string> = new Set(['connection', 'git', 'agent_token', 'trigger_secret'])

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null)

const isKind = (value: unknown): value is SecretCard['kind'] =>
  typeof value === 'string' && KINDS.has(value)

const appSecretOf = (card: Record<string, unknown>): AppSecretCard | null => {
  const slug = text(card.app_slug)
  const name = text(card.name)
  if (!slug || !name) return null
  return {
    kind: 'data_app_secret',
    app_slug: slug,
    app_name: text(card.app_name) ?? slug,
    name,
    label: text(card.label) ?? name,
    stored: card.stored === true,
    draft: card.draft === true,
  }
}

export const secretCardOf = (part: ToolPart): OfferedSecret | null => {
  if (part.state !== 'output-available' || part.result === undefined) return null
  if (!SERVERS.some((prefix) => part.tool.startsWith(prefix))) return null
  if (bareName(part.tool) !== 'agent_secret_offer') return null
  const out = unwrapped(part.result)
  if (!isRecord(out) || !isRecord(out.secret_card)) return null
  const card = out.secret_card
  if (card.kind === 'data_app_secret') return appSecretOf(card)
  const agentId = text(card.agent_id)
  const agentSlug = text(card.agent_slug)
  const label = text(card.label)
  if (!isKind(card.kind) || !agentId || !agentSlug || !label) return null
  return {
    kind: card.kind,
    agent_id: agentId,
    agent_slug: agentSlug,
    agent_name: text(card.agent_name),
    ref: text(card.ref) ?? '',
    label,
    binding: text(card.binding),
    trigger_id: text(card.trigger_id),
    stored: card.stored === true,
  }
}
