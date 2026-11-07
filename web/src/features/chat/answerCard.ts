import type { DeltaChipProps, DeltaMovement } from '../../patterns/DeltaChip'
import { claimRefOf, type ClaimRef } from './citation'
import type { ChatMessage, SourceClaim } from './model'
import { claimName, escapeLinkText } from './sources'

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

export const CITE_PREFIX = '#answer-source-'
const SOURCE_MARKER = /\[source:\s*(.+?)\]((?:[ \t]*\[[^\]\n]*\])*)[ \t]*$/i
const FENCE_LINE = /^\s*(`{3,}|~{3,})(.*)$/

export interface LinkedSources {
  markdown: string
  cited: ClaimRef[]
}

export const linkBulletSources = (
  markdown: string,
  claims: readonly SourceClaim[],
): LinkedSources => {
  const cited: ClaimRef[] = []
  let fence: string | null = null
  const lines = markdown.split('\n').map((line) => {
    const fenceLine = FENCE_LINE.exec(line)
    const marks = fenceLine?.[1] ?? ''
    if (fence === null && fenceLine) fence = marks
    else if (
      fence !== null &&
      fenceLine &&
      marks[0] === fence[0] &&
      marks.length >= fence.length &&
      !(fenceLine[2] ?? '').trim()
    )
      fence = null
    else if (fence === null) {
      const match = SOURCE_MARKER.exec(line)
      if (!match) return line
      const before = line.slice(0, match.index).trimEnd()
      if ((before.match(/`/g) ?? []).length % 2 === 1) return line
      const notes = match[2] ?? ''
      const wanted = (match[1] ?? '').trim().replace(/^`|`$/g, '')
      const claim = claims.find((c) => c.ref === wanted)
      const ref = claim ? claimRefOf(claim) : null
      if (!claim || !ref) return `${before}${notes}`
      cited.push(ref)
      return `${before} [${escapeLinkText(claimName(claim))}](${CITE_PREFIX}${cited.length - 1})${notes}`
    }
    return line
  })
  return { markdown: lines.join('\n'), cited }
}
