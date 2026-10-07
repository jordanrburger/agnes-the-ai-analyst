import { useEffect, useState } from 'react'
import type { AdminChatClient } from './api'

type TailStatus = 'connecting' | 'live' | 'no_log' | 'closed' | 'failed'

const MAX_LINES = 500

const STATUS_TEXT: Record<TailStatus, string> = {
  connecting: 'Connecting…',
  live: 'Following run.log — new lines appear as they are written.',
  no_log: 'This session has no run.log yet.',
  closed: 'Tail closed.',
  failed: 'Tail failed.',
}

function socketUrl(wsUrl: string) {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${proto}//${window.location.host}${wsUrl}`
}

export function SessionTail({
  chatId,
  client,
  onError,
}: {
  chatId: string
  client: AdminChatClient
  onError: (message: string) => void
}) {
  const [status, setStatus] = useState<TailStatus>('connecting')
  const [lines, setLines] = useState<string[]>([])

  useEffect(() => {
    let socket: WebSocket | null = null
    let cancelled = false
    client.tailTicket(chatId).then(
      ({ ws_url }) => {
        if (cancelled) return
        socket = new WebSocket(socketUrl(ws_url))
        socket.onopen = () => setStatus('live')
        socket.onmessage = (ev: MessageEvent<string>) => {
          const msg = JSON.parse(ev.data) as { type?: string; text?: string }
          if (msg.type === 'line' && typeof msg.text === 'string') {
            const text = msg.text
            setLines((current) => [...current, text].slice(-MAX_LINES))
          } else if (msg.type === 'no_log') {
            setStatus('no_log')
          }
        }
        socket.onclose = (ev: CloseEvent) => {
          if (cancelled) return
          const normal = ev.code === 1000 || ev.code === 1001
          if (!normal) onError(`Tail failed: connection closed (${ev.code})`)
          setStatus((current) => (current === 'no_log' ? current : normal ? 'closed' : 'failed'))
        }
      },
      (e: Error) => {
        if (cancelled) return
        setStatus('failed')
        onError('Tail failed: ' + e.message)
      },
    )
    return () => {
      cancelled = true
      socket?.close()
    }
  }, [chatId, client, onError])

  return (
    <>
      <p role="status">{STATUS_TEXT[status]}</p>
      {lines.length > 0 && (
        <pre className="tw:m-0 tw:whitespace-pre-wrap tw:break-all tw:font-mono tw:text-xs">
          {lines.join('\n')}
        </pre>
      )}
    </>
  )
}
