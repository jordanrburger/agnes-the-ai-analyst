import type { ApiClient } from '../../api/client'
import { chatApi } from '../chat/api'
import { PreviewError, type PreviewTransport } from './previewSession'

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const text = (value: unknown) => (typeof value === 'string' ? value : undefined)

function refusalDetail(body: unknown): PreviewError['detail'] {
  const detail = isRecord(body) ? body.detail : undefined
  if (!isRecord(detail)) return {}
  return {
    kind: text(detail.kind) || text(detail.error),
    hint: text(detail.hint),
    open: detail.open,
    cap: detail.cap,
    retry_after_seconds: detail.retry_after_seconds,
  }
}

export function previewTransport(api: ApiClient): PreviewTransport {
  const chat = chatApi(api)
  return {
    create: async (slug, extras) => {
      const { data, error, response } = await api.POST('/api/chat/sessions', {
        body: {
          surface: 'web',
          memory_off: false,
          ...(slug ? { agent_slug: slug } : {}),
          ...extras,
        },
      })
      if (!response.ok || !data)
        throw new PreviewError('refused', '', response.status, refusalDetail(error))
      return { id: data.id, wsUrl: data.ws_url }
    },
    ticket: async (sessionId) => (await chat.ticket(sessionId)).wsUrl,
    archive: (sessionId) => {
      void api
        .DELETE('/api/chat/sessions/{chat_id}', {
          params: { path: { chat_id: sessionId } },
          keepalive: true,
        })
        .catch(() => undefined)
    },
    connect: (wsUrl, handlers) => {
      const proto = window.location.protocol === 'https:' ? 'wss' : 'ws'
      const ws = new WebSocket(`${proto}://${window.location.host}${wsUrl}`)
      ws.addEventListener('open', handlers.onOpen)
      ws.addEventListener('message', (event) => {
        if (typeof event.data === 'string') handlers.onMessage(event.data)
      })
      ws.addEventListener('error', handlers.onError)
      ws.addEventListener('close', handlers.onClose)
      return {
        send: (data) => ws.send(data),
        close: () => ws.close(),
        isOpen: () => ws.readyState === WebSocket.OPEN,
      }
    },
  }
}
