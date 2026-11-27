import { useEffect, useRef } from 'react'
import type { ApiClient } from '../../api/client'

export const HOME_ITEM_NUMBER = 'number'
export const HOME_ITEM_NEEDS_YOU = 'needs_you'

type HomeItem = typeof HOME_ITEM_NUMBER | typeof HOME_ITEM_NEEDS_YOU

export const HOME_KINDS = [
  'artifact',
  'metric',
  'usage',
  'check',
  'approval',
  'question',
  'finding',
  'task',
  'review',
  'mention',
  'access',
  'agent',
  'meeting',
  'signal',
  'other',
] as const

export type HomeKind = (typeof HOME_KINDS)[number]

const KNOWN = new Set<string>(HOME_KINDS)

export function trackKind(raw: string | null | undefined): HomeKind | undefined {
  if (!raw) return undefined
  return KNOWN.has(raw) ? (raw as HomeKind) : 'other'
}

const INBOX_KINDS: [RegExp, HomeKind][] = [
  [/approv/, 'approval'],
  [/question|(^|_)ask(_|$)/, 'question'],
  [/finding|signal|monitor|alert|anomal/, 'finding'],
  [/task/, 'task'],
  [/review/, 'review'],
  [/comment|mention|reply/, 'mention'],
  [/access|share|grant|invite/, 'access'],
  [/agent|run/, 'agent'],
]

export function inboxKind(raw: string | null | undefined): HomeKind {
  const kind = (raw ?? '').toLowerCase()
  return INBOX_KINDS.find(([pattern]) => pattern.test(kind))?.[1] ?? 'other'
}

export function needsYouTrack(kind: string | null | undefined) {
  return {
    'data-track-item': HOME_ITEM_NEEDS_YOU,
    'data-track-kind': trackKind(kind),
  } as const
}

export function homeItemOf(target: EventTarget | null): { item: HomeItem; kind?: HomeKind } | null {
  if (!(target instanceof Element)) return null
  const marked = target.closest<HTMLElement>('[data-track-item]')
  if (!marked) return null
  const item = marked.dataset.trackItem
  if (item === HOME_ITEM_NUMBER) {
    const opener = target.closest('.metric-tile__link')
    if (!opener || !marked.contains(opener)) return null
  } else if (item !== HOME_ITEM_NEEDS_YOU) return null
  return { item, kind: trackKind(marked.dataset.trackKind) }
}

type HomeEvent =
  | { event: 'home.viewed'; layout: 'focus' | 'classic' }
  | { event: 'home.item_opened'; item: HomeItem; kind?: HomeKind }

function send(api: ApiClient, body: HomeEvent) {
  void api.POST('/api/me/home-events', { body }).catch(() => undefined)
}

export function useHomeEvents(
  api: ApiClient,
  { layout, enabled, paused }: { layout: 'focus' | 'classic'; enabled: boolean; paused: boolean },
) {
  const pausedRef = useRef(paused)
  pausedRef.current = paused
  const layoutAtOpen = useRef(layout)
  useEffect(() => {
    if (enabled) send(api, { event: 'home.viewed', layout: layoutAtOpen.current })
  }, [api, enabled])
  useEffect(() => {
    if (!enabled) return
    const onClick = (event: MouseEvent) => {
      if (pausedRef.current) return
      if (event.type === 'auxclick' && event.button !== 1) return
      const opened = homeItemOf(event.target)
      if (!opened) return
      // A middle-click only opens something when it lands on a real link.
      if (event.type === 'auxclick' && !(event.target as Element).closest('a[href]')) return
      send(api, { event: 'home.item_opened', ...opened })
    }
    document.addEventListener('click', onClick, true)
    document.addEventListener('auxclick', onClick, true)
    return () => {
      document.removeEventListener('click', onClick, true)
      document.removeEventListener('auxclick', onClick, true)
    }
  }, [api, enabled])
}
