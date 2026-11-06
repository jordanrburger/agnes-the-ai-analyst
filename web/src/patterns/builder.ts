import { useCallback, useRef, useState } from 'react'
import { ApiError } from '../api/errors'

export type BuilderRole = 'user' | 'assistant'

export interface BuilderMessage {
  role: BuilderRole
  text: string
}

export interface BuilderSlot {
  key: string
  label: string
  known: boolean
}

export interface BuilderTurnRequest<D> {
  message: string
  history: BuilderMessage[]
  draft: D
}

export interface BuilderTurnReply<P> {
  reply: string
  patch: P
  suggestions: string[]
  engine: string
  slots?: BuilderSlot[]
}

export interface BuilderConversationOptions<D, P> {
  draft: D
  send: (
    request: BuilderTurnRequest<D>,
    signal: AbortSignal,
    stream: (text: string) => void,
  ) => Promise<BuilderTurnReply<P>>
  onPatch: (patch: P) => void
  suggestions?: string[]
  initialMessages?: BuilderMessage[]
}

export interface BuilderConversation {
  messages: BuilderMessage[]
  suggestions: string[]
  engine: string | null
  slots: BuilderSlot[]
  pending: boolean
  streaming?: string
  error: string | null
  ask: (text: string) => void
  stop: () => void
}

export function builderErrorText(error: unknown): string {
  if (error instanceof ApiError && error.detail && typeof error.detail === 'object') {
    const { hint, message } = error.detail as { hint?: unknown; message?: unknown }
    if (typeof hint === 'string' && hint) return hint
    if (typeof message === 'string' && message) return message
  }
  return error instanceof Error ? error.message : String(error)
}

function answered(messages: BuilderMessage[]): BuilderMessage[] {
  return messages.filter(
    (entry, index) => entry.role === 'assistant' || messages[index + 1]?.role === 'assistant',
  )
}

export function useBuilderConversation<D, P>({
  draft,
  send,
  onPatch,
  suggestions: initialSuggestions = [],
  initialMessages = [],
}: BuilderConversationOptions<D, P>): BuilderConversation {
  const [messages, setMessages] = useState<BuilderMessage[]>(initialMessages)
  const [suggestions, setSuggestions] = useState<string[]>(initialSuggestions)
  const [engine, setEngine] = useState<string | null>(null)
  const [slots, setSlots] = useState<BuilderSlot[]>([])
  const [pending, setPending] = useState(false)
  const [streaming, setStreaming] = useState('')
  const [error, setError] = useState<string | null>(null)
  const latest = useRef({ draft, messages, send, onPatch })
  latest.current = { draft, messages, send, onPatch }
  const inflight = useRef<AbortController | null>(null)

  const ask = useCallback((text: string) => {
    const message = text.trim()
    if (!message || inflight.current) return
    const { draft: current, messages: history, send: post } = latest.current
    const controller = new AbortController()
    inflight.current = controller
    setMessages([...history, { role: 'user', text: message }])
    setSuggestions([])
    setError(null)
    setStreaming('')
    setPending(true)
    post({ message, history: answered(history), draft: current }, controller.signal, (partial) => {
      if (!controller.signal.aborted) setStreaming(partial)
    })
      .then((turn) => {
        if (controller.signal.aborted) return
        latest.current.onPatch(turn.patch)
        setMessages((prev) => [...prev, { role: 'assistant', text: turn.reply }])
        setSuggestions(turn.suggestions)
        setEngine(turn.engine)
        if (turn.slots) setSlots(turn.slots)
      })
      .catch((failure: unknown) => {
        if (controller.signal.aborted) return
        setError(builderErrorText(failure))
      })
      .finally(() => {
        if (inflight.current !== controller) return
        inflight.current = null
        setStreaming('')
        setPending(false)
      })
  }, [])

  const stop = useCallback(() => {
    inflight.current?.abort()
    inflight.current = null
    setStreaming('')
    setPending(false)
  }, [])

  return { messages, suggestions, engine, slots, pending, streaming, error, ask, stop }
}
