import { useEffect, useRef } from 'react'
import type { PanelConversation } from '../agent-conversation/model'
import type { ConversationArtifact } from './model'
import type { SavedEntry } from './useLibrarySaves'

export interface ShownSession {
  sessionId: string | null
  pinned: boolean
}

export interface ShownSessionInput {
  chatId: string | null
  lookingForMain: boolean
  threadKnown: boolean
  isTopic: boolean
  ownThread: boolean
  conversationSettled: boolean
  readOnly: boolean
  liveSessionId: string | null
}

export const shownSession = (input: ShownSessionInput): ShownSession | null => {
  if (input.chatId === null) return input.lookingForMain ? null : { sessionId: null, pinned: false }
  if (!input.threadKnown) return null
  if (input.isTopic || !input.ownThread) return { sessionId: input.chatId, pinned: true }
  if (!input.conversationSettled) return null
  const earlier = input.liveSessionId !== null && input.liveSessionId !== input.chatId
  return { sessionId: input.chatId, pinned: input.readOnly || earlier }
}

const PAINT_FALLBACK_MS = 250

export const afterNextPaint = (run: () => void) => {
  let done = false
  const once = () => {
    if (done) return
    done = true
    run()
  }
  let timer = 0
  const frame = window.requestAnimationFrame(() => {
    timer = window.setTimeout(once, 0)
  })
  const fallback = window.setTimeout(once, PAINT_FALLBACK_MS)
  return () => {
    window.cancelAnimationFrame(frame)
    window.clearTimeout(timer)
    window.clearTimeout(fallback)
  }
}

const useLatest = <T>(value: T) => {
  const ref = useRef(value)
  useEffect(() => {
    ref.current = value
  })
  return ref
}

export const useSessionReport = (
  agentId: string | null,
  shown: ShownSession | null,
  report: ((sessionId: string | null, pinned: boolean) => void) | null,
) => {
  const sent = useRef<string | null>(null)
  const latest = useLatest(report)
  const sessionId = shown?.sessionId ?? null
  const pinned = shown?.pinned ?? false
  const ready = agentId !== null && shown !== null && report !== null
  useEffect(() => {
    if (!ready || agentId === null) return
    const key = `${agentId}:${sessionId ?? ''}:${pinned}`
    if (sent.current === key) return
    sent.current = key
    latest.current?.(sessionId, pinned)
  }, [ready, agentId, sessionId, pinned, latest])
}

export const useArtifactsReport = (
  agentId: string | null,
  sessionId: string | null,
  artifacts: readonly ConversationArtifact[],
  beside: boolean,
  saves: readonly SavedEntry[],
  report: ((conversation: PanelConversation) => void) | null,
) => {
  const sent = useRef<string | null>(null)
  const latest = useLatest(report)
  const enabled = agentId !== null && report !== null
  useEffect(() => {
    if (!enabled) return
    const key = JSON.stringify([agentId, sessionId, beside, artifacts, saves])
    if (sent.current === key) return
    sent.current = key
    latest.current?.({ sessionId, artifacts, beside, saves })
  }, [enabled, agentId, sessionId, artifacts, beside, saves, latest])
}

export const useHistoryPaintedReport = (
  chatId: string | null,
  painted: boolean,
  report: (() => void) | null,
) => {
  const sent = useRef<string | null | undefined>(undefined)
  const latest = useLatest(report)
  const enabled = report !== null
  useEffect(() => {
    if (!painted || !enabled || sent.current === chatId) return
    return afterNextPaint(() => {
      sent.current = chatId
      latest.current?.()
    })
  }, [chatId, painted, enabled, latest])
}
