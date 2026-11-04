import { useEffect, useRef } from 'react'
import { HISTORY_PAINTED_MESSAGE } from '../agents-list/usePaintGate'
import {
  ARTIFACTS_MESSAGE,
  HEADER_SHOWN_MESSAGE,
  SESSION_MESSAGE,
  tellParent,
} from '../agent-conversation/model'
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
  conversationSettled: boolean
  readOnly: boolean
  liveSessionId: string | null
}

export const shownSession = (input: ShownSessionInput): ShownSession | null => {
  if (input.chatId === null) return input.lookingForMain ? null : { sessionId: null, pinned: false }
  if (!input.threadKnown) return null
  if (input.isTopic) return { sessionId: input.chatId, pinned: true }
  if (!input.conversationSettled) return null
  const earlier = input.liveSessionId !== null && input.liveSessionId !== input.chatId
  return { sessionId: input.chatId, pinned: input.readOnly || earlier }
}

const PAINT_FALLBACK_MS = 250

const afterNextPaint = (run: () => void) => {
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

export const useHeaderShownReport = (agentId: string | null) => {
  useEffect(() => {
    if (agentId) tellParent({ type: HEADER_SHOWN_MESSAGE, agentId })
  }, [agentId])
}

export const useSessionReport = (agentId: string | null, shown: ShownSession | null) => {
  const sent = useRef<string | null>(null)
  const sessionId = shown?.sessionId ?? null
  const pinned = shown?.pinned ?? false
  const ready = agentId !== null && shown !== null
  useEffect(() => {
    if (!ready || agentId === null) return
    const key = `${agentId}:${sessionId ?? ''}:${pinned}`
    if (sent.current === key) return
    sent.current = key
    tellParent({ type: SESSION_MESSAGE, agentId, sessionId, pinned })
  }, [ready, agentId, sessionId, pinned])
}

export const useArtifactsReport = (
  agentId: string | null,
  sessionId: string | null,
  artifacts: readonly ConversationArtifact[],
  beside: boolean,
  saves: readonly SavedEntry[],
) => {
  const sent = useRef<string | null>(null)
  useEffect(() => {
    if (!agentId) return
    const key = JSON.stringify([agentId, sessionId, beside, artifacts, saves])
    if (sent.current === key) return
    sent.current = key
    tellParent({ type: ARTIFACTS_MESSAGE, agentId, sessionId, artifacts, beside, saves })
  }, [agentId, sessionId, artifacts, beside, saves])
}

export const useHistoryPaintedReport = (chatId: string | null, painted: boolean) => {
  const sent = useRef<string | null | undefined>(undefined)
  useEffect(() => {
    if (!painted || window.parent === window || sent.current === chatId) return
    return afterNextPaint(() => {
      sent.current = chatId
      tellParent({ type: HISTORY_PAINTED_MESSAGE, chatId })
    })
  }, [chatId, painted])
}
