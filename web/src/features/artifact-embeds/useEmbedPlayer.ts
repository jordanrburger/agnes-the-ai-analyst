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

interface Registered {
  frame: HTMLIFrameElement
  src: string
}

const readerActing = (): boolean => {
  const activation = navigator.userActivation
  return !!activation && activation.isActive === true
}

export function useEmbedPlayer({ enabled, readerOrigin }: EmbedPlayerOptions) {
  const [state, setState] = useState<EmbedPlayerState | null>(null)
  const stateRef = useRef<EmbedPlayerState | null>(null)
  const frames = useRef(new Map<string, Registered>())
  const dismissed = useRef(new Set<string>())
  const lastAt = useRef(new Map<string, number>())

  const commit = useCallback((next: EmbedPlayerState | null) => {
    stateRef.current = next
    setState(next)
  }, [])

  const frameRef = useCallback(
    (key: string, src: string, mirror?: { current: HTMLIFrameElement | null }) =>
      (frame: HTMLIFrameElement | null) => {
        if (mirror) mirror.current = frame
        if (!frame) return
        const known = frames.current.get(key)
        if (!known || known.frame !== frame || known.src !== src) {
          dismissed.current.delete(key)
          lastAt.current.delete(key)
        }
        frames.current.set(key, { frame, src })
      },
    [],
  )

  useEffect(() => {
    if (!enabled || !readerOrigin) return
    const onMessage = (event: MessageEvent) => {
      if (!event.source) return
      let key: string | null = null
      for (const [candidate, entry] of frames.current) {
        if (entry.frame.isConnected && entry.frame.contentWindow === event.source) key = candidate
      }
      if (key === null) return
      const request = parseEmbedRequest(event.data)
      if (!request) return
      if (stateRef.current) return
      const acting = readerActing()
      if (!acting && dismissed.current.has(key)) return
      const now = Date.now()
      const previous = lastAt.current.get(key)
      if (previous !== undefined && now - previous < EMBED_REQUEST_GAP_MS) return
      lastAt.current.set(key, now)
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
    dismissed.current.add(current.frameKey)
    commit(null)
    frames.current.get(current.frameKey)?.frame.focus()
  }, [commit])

  return { state, frameRef, play, close }
}

export type EmbedPlayer = ReturnType<typeof useEmbedPlayer>
