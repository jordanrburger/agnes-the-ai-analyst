import type { ChatMessage, TranscriptItem, TranscriptState } from '../chat/model'
import type { ConnectionCard } from './api'

export const PICKED_PREFIX = 'local-card-'

const OFFER_TOOL = 'mcp__agnes__connection_offer'

export interface PickedCard {
  card: ConnectionCard
  at: string
}

const storageKey = (sessionId: string) => `agnes:picked-connections:${sessionId}`

const isPicked = (value: unknown): value is PickedCard =>
  typeof value === 'object' &&
  value !== null &&
  typeof Reflect.get(value, 'at') === 'string' &&
  typeof Reflect.get(value, 'card') === 'object' &&
  Reflect.get(value, 'card') !== null

const upToDate = (picked: PickedCard): PickedCard =>
  picked.card.kind === 'request_access' && picked.card.admin && picked.card.href
    ? { ...picked, card: { ...picked.card, kind: 'setup_needed' } }
    : picked

export const loadPicked = (sessionId: string): PickedCard[] => {
  try {
    const parsed: unknown = JSON.parse(sessionStorage.getItem(storageKey(sessionId)) ?? '[]')
    return Array.isArray(parsed) ? parsed.filter(isPicked).map(upToDate) : []
  } catch {
    return []
  }
}

export const savePicked = (sessionId: string, picked: readonly PickedCard[]) => {
  try {
    sessionStorage.setItem(storageKey(sessionId), JSON.stringify(picked))
  } catch {
    return
  }
}

const pickedMessage = (picked: PickedCard, index: number): TranscriptItem => {
  const message: ChatMessage = {
    id: `${PICKED_PREFIX}${index}`,
    role: 'assistant',
    createdAt: picked.at,
    parts: [
      {
        type: 'tool',
        tool: OFFER_TOOL,
        tool_use_id: `${PICKED_PREFIX}${index}`,
        state: 'output-available',
        args: {},
        result: { connection_card: picked.card },
      },
    ],
  }
  return { kind: 'message', message }
}

const itemTime = (item: TranscriptItem): number => {
  const at =
    item.kind === 'message'
      ? item.message.createdAt
      : item.kind === 'cleared'
        ? item.cleared.createdAt
        : undefined
  return at ? Date.parse(at) : Number.NaN
}

export const withPicked = (
  items: readonly TranscriptItem[],
  picked: readonly PickedCard[],
): TranscriptItem[] => {
  const merged = [...items]
  picked.forEach((entry, index) => {
    const at = Date.parse(entry.at)
    const after = merged.findIndex((item) => itemTime(item) > at)
    merged.splice(after === -1 ? merged.length : after, 0, pickedMessage(entry, index))
  })
  return merged
}

export const withPickedState = (
  state: TranscriptState,
  picked: readonly PickedCard[],
): TranscriptState => (picked.length ? { ...state, items: withPicked(state.items, picked) } : state)
