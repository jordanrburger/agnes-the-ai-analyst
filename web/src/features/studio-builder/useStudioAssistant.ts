import { useCallback, useEffect, useRef, useState } from 'react'
import { z } from 'zod'
import { ApiError } from '../../api/errors'
import { browserSocket } from '../chat/api'
import type { OpenSocket, SocketLike } from '../chat/stream'
import type { BuilderTurnReply, BuilderTurnRequest } from '../../patterns/BuilderShell'
import type { DraftValues } from './model'
import type { StudioBuilderApi } from './api'

export type AssistantState =
  | { kind: 'connecting' }
  | { kind: 'ready' }
  | { kind: 'unavailable'; message: string }

interface Turn {
  text: string
  last: string
  stream: (text: string) => void
  resolve: (reply: BuilderTurnReply<null>) => void
  reject: (error: Error) => void
}

const FrameSchema = z.object({
  type: z.string(),
  text: z.string().optional(),
  content: z.string().optional(),
  message: z.string().optional(),
})

const FALLBACK = ' You can still fill in the form and create this yourself.'

export const unavailableText = (error: unknown): string => {
  const status = error instanceof ApiError ? error.status : 0
  if (status === 401 || status === 403)
    return (
      "The assistant isn't available on your account — an admin enables it by granting your " +
      'group the cloud-chat feature.' +
      FALLBACK
    )
  return (
    'The assistant could not be reached' +
    (status ? ` (the server answered ${status})` : '') +
    ' — this is not about your permissions. Try again in a moment.' +
    FALLBACK
  )
}

const parseFrame = (data: string) => {
  try {
    const parsed = FrameSchema.safeParse(JSON.parse(data))
    return parsed.success ? parsed.data : null
  } catch {
    return null
  }
}

export const applyFrame = (turn: Turn, data: string): boolean => {
  const frame = parseFrame(data)
  if (!frame) return false
  if (frame.type === 'token') {
    turn.text += frame.text ?? ''
    turn.stream(turn.text)
  } else if (frame.type === 'assistant_message') turn.last = frame.content ?? turn.last
  else if (frame.type === 'error') {
    turn.reject(new Error(frame.message || 'The assistant hit an error. Try again.'))
    return true
  } else if (frame.type === 'done' || frame.type === 'cancelled') {
    turn.resolve({
      reply: turn.text.trim() || turn.last,
      patch: null,
      suggestions: [],
      engine: 'chat',
    })
    return true
  }
  return false
}

const TERMINAL = new Set(['done', 'cancelled', 'error'])

export const isTerminalFrame = (data: string): boolean => {
  const frame = parseFrame(data)
  return frame !== null && TERMINAL.has(frame.type)
}

export function useStudioAssistant(
  client: StudioBuilderApi,
  profile: string | undefined,
  openSocket: OpenSocket = browserSocket,
) {
  const [state, setState] = useState<AssistantState>({ kind: 'connecting' })
  const socket = useRef<SocketLike | null>(null)
  const turn = useRef<Turn | null>(null)
  const draining = useRef(0)

  useEffect(() => {
    if (!profile) return
    let closed = false
    client.openSession(profile).then(
      (session) => {
        if (closed) return
        socket.current = openSocket(session.ws_url, {
          onOpen: () => setState({ kind: 'ready' }),
          onMessage: (data) => {
            if (draining.current > 0) {
              if (isTerminalFrame(data)) draining.current -= 1
              return
            }
            const current = turn.current
            if (current && applyFrame(current, data)) turn.current = null
          },
          onClose: () => {
            turn.current?.reject(
              new Error('The assistant disconnected. Reload the page to reconnect.'),
            )
            turn.current = null
          },
        })
      },
      (error: unknown) => {
        if (!closed) setState({ kind: 'unavailable', message: unavailableText(error) })
      },
    )
    return () => {
      closed = true
      socket.current?.close()
      socket.current = null
    }
  }, [client, profile, openSocket])

  const send = useCallback(
    (
      request: BuilderTurnRequest<DraftValues>,
      signal: AbortSignal,
      stream: (text: string) => void,
    ) =>
      new Promise<BuilderTurnReply<null>>((resolve, reject) => {
        const open = socket.current
        if (!open || !open.isOpen()) {
          reject(new Error('The assistant is not connected yet. Try again in a moment.'))
          return
        }
        const current: Turn = { text: '', last: '', stream, resolve, reject }
        turn.current = current
        signal.addEventListener('abort', () => {
          if (turn.current !== current) return
          turn.current = null
          draining.current += 1
          if (open.isOpen()) open.send(JSON.stringify({ type: 'cancel' }))
        })
        open.send(JSON.stringify({ type: 'user_msg', text: request.message }))
      }),
    [],
  )

  return { state, send }
}
