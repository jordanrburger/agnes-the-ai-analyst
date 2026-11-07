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

const NOT_PROSE = /^\s*(?:[-*+]\s|[#>|]|\d+[.)]\s|```)/

export const cardOf = (message: ChatMessage): AnswerCardData | null =>
  message.streaming === true ? null : (message.sources?.card ?? null)

const SENTENCE_END = /[.!?](?=\s)/g
const ABBREVIATION =
  /(?:^|[\s(])(?:[A-Za-z]|[A-Za-z]+(?:\.[A-Za-z]+)+|Mr|Mrs|Ms|Dr|Prof|vs|etc|approx|inc|ltd|co|no)$/i
const LIST_LINE = /^\s*(?:[-*+]\s|\d+[.)]\s|#)/

const balanced = (text: string) =>
  (text.match(/\*\*/g) ?? []).length % 2 === 0 &&
  (text.replace(/\*\*/g, '').match(/\*/g) ?? []).length % 2 === 0 &&
  (text.match(/(?<![A-Za-z0-9])_|_(?![A-Za-z0-9])/g) ?? []).length % 2 === 0 &&
  (text.match(/`/g) ?? []).length % 2 === 0 &&
  (text.match(/\[/g) ?? []).length === (text.match(/\]/g) ?? []).length

const firstSentenceEnd = (paragraph: string): number => {
  for (const match of paragraph.matchAll(SENTENCE_END)) {
    const cut = match.index + 1
    const before = paragraph.slice(0, match.index)
    const startsLowercase = /^\s+[a-z]/.test(paragraph.slice(cut))
    const abbreviated = match[0] === '.' && (ABBREVIATION.test(before) || startsLowercase)
    if (!abbreviated && balanced(paragraph.slice(0, cut))) return cut
  }
  return paragraph.length
}

export const splitHeadline = (text: string): HeadlineSplit | null => {
  const trimmed = text.trimStart()
  if (!trimmed.trim() || NOT_PROSE.test(trimmed)) return null
  const lines = trimmed.split('\n')
  const stop = lines.findIndex((line, index) => index > 0 && (!line.trim() || LIST_LINE.test(line)))
  const paragraph = (stop === -1 ? lines : lines.slice(0, stop)).join('\n')
  const cut = firstSentenceEnd(paragraph)
  return { headline: paragraph.slice(0, cut).trim(), rest: trimmed.slice(cut).trim() }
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
