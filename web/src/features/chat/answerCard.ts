import type { DeltaChipProps, DeltaMovement } from '../../patterns/DeltaChip'
import type { ChatMessage } from './model'

export type AnswerCardData = NonNullable<NonNullable<ChatMessage['sources']>['card']>

export interface CardTag {
  text: string
  chosen: boolean
}

export interface HeadlineSplit {
  headline: string
  rest: string
}

export const cardOf = (message: ChatMessage): AnswerCardData | null =>
  message.streaming === true ? null : (message.sources?.card ?? null)

const SENTENCE_END = /[.!?…]["')\]”’]*$/

export const splitHeadline = (
  text: string,
  headline: string | null | undefined,
): HeadlineSplit | null => {
  const trimmed = text.trimStart()
  const mark = headline?.trim()
  if (!mark || !SENTENCE_END.test(mark) || !trimmed.startsWith(mark)) return null
  const rest = trimmed.slice(mark.length)
  if (rest !== '' && !/^\s/.test(rest)) return null
  return { headline: mark, rest: rest.trim() }
}

const movementOf = (change: string): DeltaMovement => {
  if (/^[↑▲+]|\bup\b/i.test(change)) return 'up'
  if (/^[↓▼−-]|\bdown\b/i.test(change)) return 'down'
  return 'flat'
}

export const changesOf = (card: AnswerCardData): string[] =>
  (card.change ?? '')
    .split('|')
    .map((part) => part.trim())
    .filter(Boolean)

export const deltaOf = (change: string | undefined): DeltaChipProps | undefined =>
  change ? { movement: movementOf(change), text: change } : undefined

export const basedOnTags = (card: AnswerCardData, chooser: string): CardTag[] => [
  { text: card.period, chosen: false },
  ...(card.compare ? [{ text: `Compared with ${card.compare}`, chosen: false }] : []),
  ...card.filters.map((filter) =>
    filter.origin === 'judgment'
      ? { text: `${chooser} chose: ${filter.text}`, chosen: true }
      : { text: filter.text, chosen: false },
  ),
]
