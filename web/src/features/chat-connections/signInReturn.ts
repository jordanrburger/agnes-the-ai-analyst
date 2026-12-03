import type { ChatMessage, TranscriptItem } from '../chat/model'
import { notConnectedTarget } from '../chat/toolText'
import { connectionCardOf } from './connectionCardResult'
import { PICKED_PREFIX } from './pickedCards'
import { returnParams } from './returnParams'

const STARTED_PREFIX = 'agnes.chat.signInStarted:'

const startedKey = (chatId: string, sourceId: string) => `${STARTED_PREFIX}${chatId}:${sourceId}`

export const markSignInStarted = (
  chatId: string | null | undefined,
  sourceId: string | null | undefined,
) => {
  if (!chatId || !sourceId) return
  try {
    window.sessionStorage.setItem(startedKey(chatId, sourceId), '1')
  } catch {
    return
  }
}

export const returnedSignIn = (chatId: string | null): string | null => {
  const sourceId = returnParams().get('connected')
  if (!chatId || !sourceId) return null
  try {
    return window.sessionStorage.getItem(startedKey(chatId, sourceId)) === null ? null : sourceId
  } catch {
    return null
  }
}

export const takeSignIn = (chatId: string, sourceId: string): boolean => {
  try {
    const key = startedKey(chatId, sourceId)
    if (window.sessionStorage.getItem(key) === null) return false
    window.sessionStorage.removeItem(key)
    return true
  } catch {
    return false
  }
}

const cardName = (message: ChatMessage, sourceId: string, chatId: string): string | null => {
  for (const part of message.parts) {
    if (part.type !== 'tool') continue
    const card = connectionCardOf(part)
    if (card && card.source_id === sourceId && card.session_id === chatId) return card.name
    const target = notConnectedTarget(part.result)
    if (target?.sourceId === sourceId) return target.label
  }
  return null
}

export const signInMessage = (
  items: readonly TranscriptItem[],
  chatId: string,
  sourceId: string,
  knownName?: string | null,
): string | null => {
  const last = [...items]
    .reverse()
    .find(
      (item) =>
        item.kind === 'message' &&
        (!item.message.id.startsWith(PICKED_PREFIX) || cardName(item.message, sourceId, chatId)),
    )
  if (last?.kind !== 'message') return null
  const message = last.message
  if (message.role !== 'assistant' || message.streaming) return null
  const onCard = cardName(message, sourceId, chatId)
  if (!onCard) return null
  const name = knownName || onCard
  return message.id.startsWith(PICKED_PREFIX)
    ? `I connected ${name}. Briefly tell me what you can do for me with it.`
    : `I signed in to ${name}. Please continue.`
}
