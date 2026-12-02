import { createContext, useContext } from 'react'
import { CITE_PREFIX, linkBulletSources } from './answerCard'
import { stripTrailerFences } from './trailerFences'

export interface BubbleTarget {
  turnId: string
  anchor: string
  text: string
  copy: string
  own?: boolean
}

export interface BubbleActionsApi {
  canReact: boolean
  author: string
  quick: readonly string[]
  more: readonly string[]
  reactionOf: (turnId: string, anchor: string) => string | null
  react: (target: BubbleTarget, emoji: string | null) => void
  reply: (target: BubbleTarget) => void
  downTurn: string | null
  clearDown: () => void
}

const BubbleActionsContext = createContext<BubbleActionsApi | null>(null)

export const BubbleActionsProvider = BubbleActionsContext.Provider

export const useBubbleActions = () => useContext(BubbleActionsContext)

export const COPY_ONLY_BUBBLES: BubbleActionsApi = {
  canReact: false,
  author: '',
  quick: [],
  more: [],
  reactionOf: () => null,
  react: () => undefined,
  reply: () => undefined,
  downTurn: null,
  clearDown: () => undefined,
}

export const canReactTo = (api: BubbleActionsApi, target: BubbleTarget) =>
  api.canReact && target.turnId !== ''

export const reactionKey = (turnId: string, anchor: string) => `${turnId} ${anchor}`

export const plainBubbleText = (text: string) => text.replace(/\s+/g, ' ').trim()

export const bubbleAnchor = (text: string) => {
  const plain = plainBubbleText(text)
  let hash = 0x811c9dc5
  for (let at = 0; at < plain.length; at++) {
    hash ^= plain.charCodeAt(at)
    hash = Math.imul(hash, 0x01000193) >>> 0
  }
  return `b${hash.toString(16).padStart(8, '0')}${plain.length.toString(36)}`
}

const EXCERPT_MAX = 1000

export const clipExcerpt = (text: string) => {
  const chars = Array.from(text)
  return chars.length <= EXCERPT_MAX ? text : `${chars.slice(0, EXCERPT_MAX - 1).join('')}…`
}

const CITE_LINK = new RegExp(
  `[ \\t]?\\[(?:\\\\.|[^[\\]\\\\\\n])*\\]\\(${CITE_PREFIX.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\d+\\)`,
  'g',
)

export const quoteOf = (markdown: string) =>
  linkBulletSources(stripTrailerFences(markdown), []).markdown.replace(CITE_LINK, '').trim()

export const ownBubbleTarget = (turnId: string | undefined, text: string): BubbleTarget | null =>
  plainBubbleText(text)
    ? { turnId: turnId ?? '', anchor: bubbleAnchor(text), text, copy: text, own: true }
    : null

export const bubbleTarget = (
  turnId: string | undefined,
  text: string,
  shown: string = text,
): BubbleTarget | null => {
  const quote = quoteOf(text)
  if (!plainBubbleText(quote)) return null
  return {
    turnId: turnId ?? '',
    anchor: bubbleAnchor(text),
    text: quote,
    copy: stripTrailerFences(shown).trim(),
  }
}
