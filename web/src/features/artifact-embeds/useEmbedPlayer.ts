import { useCallback, useEffect, useRef, useState } from 'react'
import { parseEmbedRequest, playerSrc, type EmbedRequest } from './embedRequest'

export const EMBED_REQUEST_GAP_MS = 1000

export interface EmbedPlayerState {
  frameKey: string
  request: EmbedRequest
  src: string
  staged: boolean
}

export interface EmbedPlayerOptions {
  enabled: boolean
  readerOrigin: string
}

interface FrameState {
  src: string
  dismissed: boolean
  lastAt: number | undefined
}

const readerActing = (frame: HTMLIFrameElement): boolean => {
  const activation = navigator.userActivation
  return (
    !!activation && activation.isActive === true && document.activeElement === frame
  )
}

export function useEmbedPlayer({ enabled, readerOrigin }: EmbedPlayerOptions) {
  const [state, setState] = useState<EmbedPlayerState | null>(null)
  const stateRef = useRef<EmbedPlayerState | null>(null)
  const frames = useRef(new Map<string, HTMLIFrameElement>())
  const frameStates = useRef(new WeakMap<HTMLIFrameElement, FrameState>())
  const listened = useRef(new WeakSet<HTMLIFrameElement>())

  const commit = useCallback((next: EmbedPlayerState | null) => {
    stateRef.current = next
    setState(next)
  }, [])

  const frameRef = useCallback(
    (key: string, src: string, mirror?: { current: HTMLIFrameElement | null }) => {
      let held: HTMLIFrameElement | null = null
      return (frame: HTMLIFrameElement | null) => {
        if (mirror) mirror.current = frame
        if (!frame) {
          if (held && frames.current.get(key) === held) frames.current.delete(key)
          held = null
          return
        }
        held = frame
        const known = frameStates.current.get(frame)
        if (!known || known.src !== src) {
          frameStates.current.set(frame, { src, dismissed: false, lastAt: undefined })
        }
        if (!listened.current.has(frame)) {
          listened.current.add(frame)
          frame.addEventListener('load', () => {
            const current = frameStates.current.get(frame)
            if (current) {
              current.dismissed = false
              current.lastAt = undefined
            }
          })
        }
        frames.current.set(key, frame)
      }
    },
    [],
  )

  useEffect(() => {
    if (!enabled || !readerOrigin) return
    const onMessage = (event: MessageEvent) => {
      if (!event.source) return
      let key: string | null = null
      let frame: HTMLIFrameElement | null = null
      for (const [candidate, entry] of frames.current) {
        if (entry.isConnected && entry.contentWindow === event.source) {
          key = candidate
          frame = entry
        }
      }
      if (key === null || frame === null) return
      const request = parseEmbedRequest(event.data)
      if (!request) return
      if (stateRef.current) return
      const frameState = frameStates.current.get(frame)
      if (!frameState) return
      const now = Date.now()
      if (frameState.lastAt !== undefined && now - frameState.lastAt < EMBED_REQUEST_GAP_MS) return
      frameState.lastAt = now
      const acting = !frameState.dismissed && readerActing(frame)
      commit({
        frameKey: key,
        request,
        src: playerSrc(readerOrigin, request),
        staged: !acting,
      })
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [enabled, readerOrigin, commit])

  const play = useCallback(() => {
    const current = stateRef.current
    if (current?.staged) commit({ ...current, staged: false })
  }, [commit])

  const close = useCallback(() => {
    const current = stateRef.current
    if (!current) return
    const frame = frames.current.get(current.frameKey)
    const frameState = frame ? frameStates.current.get(frame) : undefined
    if (frameState) frameState.dismissed = true
    commit(null)
    frame?.focus()
  }, [commit])

  return { state, frameRef, play, close }
}

export type EmbedPlayer = ReturnType<typeof useEmbedPlayer>
