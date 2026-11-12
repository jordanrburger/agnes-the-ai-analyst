import { useEffect, useRef } from 'react'
import type { ApiClient } from '../../api/client'
import { parsePresenceFrame, type PresenceFrame } from './voicePresence'

const PING_MS = 30_000
const BACKOFF_MIN_MS = 1000
const BACKOFF_MAX_MS = 30_000
const MAX_HARD_REJECTS = 3
const REFUSED_CLOSES: ReadonlySet<number> = new Set([4403, 4503])
const NO_RETRY_STATUSES: ReadonlySet<number> = new Set([401, 403, 404, 405, 501])

const statusSocketUrl = (path: string) => {
  const proto = window.location.protocol === 'https:' ? 'wss://' : 'ws://'
  return `${proto}${window.location.host}${path}`
}

const parseJson = (data: string): unknown => {
  try {
    return JSON.parse(data)
  } catch {
    return null
  }
}

export const useVoiceFrames = (
  api: ApiClient,
  enabled: boolean,
  onFrame: (frame: PresenceFrame) => void,
) => {
  const handler = useRef(onFrame)
  useEffect(() => {
    handler.current = onFrame
  })

  useEffect(() => {
    if (!enabled) return
    let stopped = false
    let socket: WebSocket | null = null
    let backoff = BACKOFF_MIN_MS
    let hardRejects = 0
    let retry: ReturnType<typeof setTimeout> | null = null
    let ping: ReturnType<typeof setInterval> | null = null

    const stopPing = () => {
      if (ping !== null) clearInterval(ping)
      ping = null
    }

    const scheduleReconnect = () => {
      if (stopped || retry !== null) return
      const delay = backoff
      backoff = Math.min(backoff * 2, BACKOFF_MAX_MS)
      retry = setTimeout(() => {
        retry = null
        void connect()
      }, delay)
    }

    const connect = async () => {
      if (stopped || socket) return
      const { data, response } = await api
        .POST('/api/chat/status/ticket')
        .catch(() => ({ data: undefined, response: undefined }))
      if (stopped) return
      if (!response) {
        scheduleReconnect()
        return
      }
      if (NO_RETRY_STATUSES.has(response.status)) {
        stopped = true
        return
      }
      if (!response.ok || !data?.ws_url) {
        scheduleReconnect()
        return
      }
      let next: WebSocket
      try {
        next = new WebSocket(statusSocketUrl(data.ws_url))
      } catch {
        scheduleReconnect()
        return
      }
      socket = next
      next.onmessage = (event: MessageEvent) => {
        if (typeof event.data !== 'string') return
        const raw = parseJson(event.data)
        if (typeof raw === 'object' && raw !== null && 'type' in raw && raw.type === 'ready') {
          backoff = BACKOFF_MIN_MS
          hardRejects = 0
          stopPing()
          ping = setInterval(() => {
            if (next.readyState !== WebSocket.OPEN) return
            try {
              next.send(JSON.stringify({ type: 'ping' }))
            } catch {
              return
            }
          }, PING_MS)
          return
        }
        const frame = parsePresenceFrame(raw)
        if (frame) handler.current(frame)
      }
      next.onclose = (event: CloseEvent) => {
        socket = null
        stopPing()
        if (stopped) return
        if (REFUSED_CLOSES.has(event.code)) {
          hardRejects += 1
          if (hardRejects >= MAX_HARD_REJECTS) {
            stopped = true
            return
          }
        }
        scheduleReconnect()
      }
    }

    void connect()
    return () => {
      stopped = true
      stopPing()
      if (retry !== null) clearTimeout(retry)
      socket?.close()
    }
  }, [api, enabled])
}
