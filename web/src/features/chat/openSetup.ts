import type { TranscriptItem } from './model'
import { messageText } from './segments'
import { setupChoicesOf, type SetupChoice } from './setupAnswers'

const KEY_OR_BUTTON = /^\s*(?:(?:[1-9]|s|skip)\s*|(?:[1-9]|S): [^\n]+)$/i
const LISTED = /^\s*([1-9])\.\s+(.+?)\s*$/

const normalized = (text: string) =>
  text
    .trim()
    .replace(/[.\s]+$/, '')
    .toLowerCase()

export const isSetupAnswer = (text: string, choices: readonly SetupChoice[]): boolean => {
  if (KEY_OR_BUTTON.test(text)) return true
  const [, digit, label] = LISTED.exec(text) ?? []
  const choice = digit ? choices[Number(digit) - 1] : undefined
  return (
    choice !== undefined && label !== undefined && normalized(label) === normalized(choice.label)
  )
}

export const openSetupIndex = (items: readonly TranscriptItem[]): number => {
  for (let i = items.length - 1; i >= 0; i -= 1) {
    const item = items[i]
    if (item?.kind !== 'message' || item.message.role !== 'assistant') continue
    const choices = setupChoicesOf(messageText(item.message.parts))
    if (choices.length === 0) continue
    const answered = items
      .slice(i + 1)
      .some(
        (later) =>
          later.kind === 'message' &&
          later.message.role === 'user' &&
          isSetupAnswer(messageText(later.message.parts), choices),
      )
    return answered ? -1 : i
  }
  return -1
}
