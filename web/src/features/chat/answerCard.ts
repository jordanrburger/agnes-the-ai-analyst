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
const EMPHASIS = /[*_~`]/
const TRAILING = /["')\]”’.!?…*_~`]/

const withoutEmphasis = (text: string): { plain: string; origin: number[] } => {
  const kept: string[] = []
  const origin: number[] = []
  ;[...text].forEach((char, index) => {
    if (EMPHASIS.test(char)) return
    kept.push(char)
    origin.push(index)
  })
  return { plain: kept.join(''), origin }
}

const stripTrailing = (text: string): string => {
  let end = text.length
  while (end > 0 && TRAILING.test(text[end - 1] ?? '')) end -= 1
  return text.slice(0, end)
}

export const splitHeadline = (
  text: string,
  headline: string | null | undefined,
): HeadlineSplit | null => {
  const trimmed = text.trimStart()
  const wanted = stripTrailing(withoutEmphasis(headline?.trim() ?? '').plain).trim()
  if (!wanted) return null
  const { plain, origin } = withoutEmphasis(trimmed)
  if (!plain.startsWith(wanted)) return null
  let end = (origin[wanted.length - 1] ?? -1) + 1
  while (end < trimmed.length && TRAILING.test(trimmed[end] ?? '')) end += 1
  const rest = trimmed.slice(end)
  const atBoundary = rest === '' || /^\s/.test(rest)
  const closesSentence =
    rest === '' ||
    /^[ \t]*\n/.test(rest) ||
    SENTENCE_END.test(trimmed.slice(0, end).replace(/[*_~`]+$/, ''))
  if (!atBoundary || !closesSentence) return null
  return { headline: trimmed.slice(0, end), rest: rest.trim() }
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
  change
    ? { movement: movementOf(change), text: change.replace(/^[↑↓▲▼↗↘]\s*/, '') || change }
    : undefined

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
