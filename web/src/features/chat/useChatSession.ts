import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { chatApi, browserSocket } from './api'
import { chatErrorCopy } from './errorCopy'
import { emptyTranscript, type TranscriptState } from './model'
import { createChatStream, type OpenSocket, type StreamStatus } from './stream'
import { transcriptReducer } from './transcriptReducer'

export interface ChatSessionOptions {
  api: ApiClient
  chatId: string | null
  brand: string
  onCreated: (chatId: string) => void
  onRestoreDraft: (text: string) => void
  openSocket?: OpenSocket
}

export interface ChatSession {
  state: TranscriptState
  status: StreamStatus
  loading: boolean
  loadError: string | null
  send: (text: string) => void
  resend: (clientMsgId: string) => string
  discard: (clientMsgId: string) => void
  stop: () => void
}

const newClientMsgId = () => crypto.randomUUID()

const messageText = (state: TranscriptState, clientMsgId: string) => {
  for (const item of state.items) {
    if (item.kind === 'message' && item.message.clientMsgId === clientMsgId) {
      return item.message.parts.flatMap((p) => (p.type === 'text' ? [p.text] : [])).join('')
    }
  }
  return ''
}

export const useChatSession = ({
  api,
  chatId,
  brand,
  onCreated,
  onRestoreDraft,
  openSocket = browserSocket,
}: ChatSessionOptions): ChatSession => {
  const client = useMemo(() => chatApi(api), [api])
  const [state, dispatch] = useReducer(transcriptReducer, emptyTranscript)
  const [status, setStatus] = useState<StreamStatus>({ phase: 'idle' })
  const [loading, setLoading] = useState(chatId !== null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const live = useRef({ state, brand, chatId, client, onCreated, onRestoreDraft })
  const created = useRef<string | null>(null)

  useEffect(() => {
    live.current = { ...live.current, state, brand, client, onCreated, onRestoreDraft }
  })

  const reloadHistory = useCallback(async (id: string) => {
    const messages = await live.current.client.messages(id)
    if (live.current.chatId === id)
      dispatch({ type: 'history', messages, brand: live.current.brand })
  }, [])

  const [stream] = useState(() =>
    createChatStream({
      openSocket,
      mintTicket: (id) => live.current.client.ticket(id),
      cancelTurns: (id, turnIds) => live.current.client.cancel(id, turnIds),
      isTurnInFlight: () => live.current.state.turnInFlight,
      onFrame: (frame) =>
        dispatch({ type: 'frame', frame, now: Date.now(), brand: live.current.brand }),
      onFullRefresh: () => {
        const id = live.current.chatId
        if (id) reloadHistory(id).catch(() => {})
      },
      onStatus: setStatus,
      onUndelivered: (submits) => {
        dispatch({ type: 'undelivered', clientMsgIds: submits.map((s) => s.clientMsgId) })
        const last = submits[submits.length - 1]
        if (last) live.current.onRestoreDraft(last.text)
      },
      onTurn: (inFlight) => dispatch({ type: 'turn', inFlight }),
      onReadOnly: (text) => dispatch({ type: 'readOnly', text }),
    }),
  )

  useEffect(() => () => stream.close(), [stream])

  useEffect(() => {
    live.current.chatId = chatId
    if (created.current === chatId && chatId !== null) return
    dispatch({ type: 'reset' })
    stream.close()
    if (!chatId) {
      created.current = null
      setLoading(false)
      setLoadError(null)
      return
    }
    let cancelled = false
    setLoading(true)
    setLoadError(null)
    live.current.client
      .messages(chatId)
      .then((messages) => {
        if (cancelled) return
        dispatch({ type: 'history', messages, brand: live.current.brand })
        setLoading(false)
        return stream.open(chatId)
      })
      .catch(() => {
        if (cancelled) return
        setLoading(false)
        setLoadError(
          'This conversation could not be opened. It may have been deleted, or you no longer have access to it.',
        )
      })
    return () => {
      cancelled = true
    }
  }, [chatId, stream])

  const deliver = useCallback(
    async (clientMsgId: string, text: string) => {
      let id = live.current.chatId
      if (!id) {
        try {
          const session = await live.current.client.create()
          id = session.id
          created.current = id
          live.current.chatId = id
          live.current.onCreated(id)
          await stream.open(id, session.ws_url)
        } catch {
          dispatch({ type: 'undelivered', clientMsgIds: [clientMsgId] })
          dispatch({
            type: 'notice',
            notice: {
              id: `create-${clientMsgId}`,
              tone: 'error',
              text: chatErrorCopy(live.current.brand, 'cannot reach', ''),
            },
          })
          live.current.onRestoreDraft(text)
          return
        }
      }
      await stream.send(clientMsgId, text)
    },
    [stream],
  )

  const send = useCallback(
    (text: string) => {
      const clientMsgId = newClientMsgId()
      dispatch({ type: 'send', clientMsgId, text, at: new Date().toISOString() })
      deliver(clientMsgId, text).catch(() => {})
    },
    [deliver],
  )

  const resend = useCallback(
    (clientMsgId: string) => {
      const text = messageText(live.current.state, clientMsgId)
      if (!text) return ''
      dispatch({ type: 'resend', clientMsgId })
      deliver(clientMsgId, text).catch(() => {})
      return text
    },
    [deliver],
  )

  const discard = useCallback(
    (clientMsgId: string) => dispatch({ type: 'discard', clientMsgId }),
    [],
  )

  const stop = useCallback(() => stream.stop(), [stream])

  return { state, status, loading, loadError, send, resend, discard, stop }
}
