import type { TranscriptItem } from './model'
import { messageText } from './segments'
import { setupChoicesOf } from './setupAnswers'

const SETUP_ANSWER = /^\s*(?:(?:[1-9]|s|skip)\s*|(?:[1-9]|S): [^\n]+)$/i

export const isSetupAnswer = (text: string): boolean => SETUP_ANSWER.test(text)

export const openSetupIndex = (items: readonly TranscriptItem[]): number => {
  for (let i = items.length - 1; i >= 0; i -= 1) {
    const item = items[i]
    if (item?.kind !== 'message') continue
    const text = messageText(item.message.parts)
    if (item.message.role === 'user' && isSetupAnswer(text)) return -1
    if (item.message.role === 'assistant' && setupChoicesOf(text).length > 0) return i
  }
  return -1
}
