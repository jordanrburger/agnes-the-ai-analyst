import { SERVERS, bareName } from '../chat/artifactResult'
import type { ToolPart } from '../chat/model'
import { unwrapped } from '../chat/toolText'
import type { RunCard } from './api'

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null)

const right = (value: unknown): RunCard['live'] =>
  isRecord(value)
    ? { allowed: value.allowed === true, reason: text(value.reason) }
    : { allowed: false, reason: null }

export const runCardOf = (part: ToolPart): RunCard | null => {
  if (part.state !== 'output-available' || part.result === undefined) return null
  if (!SERVERS.some((prefix) => part.tool.startsWith(prefix))) return null
  if (bareName(part.tool) !== 'workflow_run_offer') return null
  const out = unwrapped(part.result)
  if (!isRecord(out) || out.status !== 'shown' || !isRecord(out.run_card)) return null
  const card = out.run_card
  const offerId = text(card.offer_id)
  const artifactId = text(card.artifact_id)
  const title = text(card.title)
  const href = text(card.href)
  const expiresAt = text(card.expires_at)
  if (!offerId || !artifactId || !title || !href || !expiresAt) return null
  return {
    offer_id: offerId,
    artifact_id: artifactId,
    title,
    owner_name: text(card.owner_name),
    yours: card.yours === true,
    instance: card.instance === true,
    version: typeof card.version === 'number' ? card.version : null,
    activation_id: text(card.activation_id),
    summary: text(card.summary),
    fields: isRecord(card.fields) ? card.fields : null,
    budget_usd: text(card.budget_usd),
    live: right(card.live),
    test: right(card.test),
    refusal: null,
    started_live: null,
    started_test: null,
    href,
    expires_at: expiresAt,
    expired: card.expired === true,
    delivery: 'card',
    link: null,
  }
}
