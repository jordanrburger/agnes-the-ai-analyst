import type { ChatMessage, TranscriptItem } from '../chat/model'
import { notConnectedTarget } from '../chat/toolText'
import { connectionCardOf } from './connectionCardResult'
import { returnParams } from './returnParams'

export type SignInReturn = { key: string; text: string }

const STORAGE_PREFIX = 'agnes.chat.signInAnnounced:'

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

export const signInReturn = (
  items: readonly TranscriptItem[],
  chatId: string | null,
): SignInReturn | null => {
  const sourceId = returnParams().get('connected')
  if (!chatId || !sourceId) return null
  const last = [...items].reverse().find((item) => item.kind === 'message')
  if (last?.kind !== 'message') return null
  const message = last.message
  if (message.role !== 'assistant' || message.streaming) return null
  const name = cardName(message, sourceId, chatId)
  if (!name) return null
  return {
    key: `${STORAGE_PREFIX}${chatId}:${sourceId}:${message.id}`,
    text: `I signed in to ${name}. Please continue.`,
  }
}

export const claimSignInReturn = (key: string): boolean => {
  try {
    if (window.sessionStorage.getItem(key) !== null) return false
    window.sessionStorage.setItem(key, '1')
    return true
  } catch {
    return true
  }
}
