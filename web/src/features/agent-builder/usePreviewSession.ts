import { useEffect, useRef, useState } from 'react'
import {
  BLANK_PREVIEW,
  createPreviewSession,
  type PreviewOptions,
  type PreviewSession,
  type PreviewState,
} from './previewSession'

export type PreviewHookOptions = Omit<PreviewOptions, 'onUpdate' | 'onHandBack'> & {
  archiveOnLeave?: boolean
}

export const handedBack = (text: string, typed: string) =>
  typed.trim() ? `${text}\n\n${typed}` : text

export function usePreviewSession(options: PreviewHookOptions) {
  const latest = useRef(options)
  latest.current = options
  const [state, setState] = useState<PreviewState>(BLANK_PREVIEW)
  const [draft, setDraft] = useState('')
  const session = useRef<PreviewSession | null>(null)
  if (!session.current) {
    session.current = createPreviewSession({
      transport: options.transport,
      resolveSlug: () => latest.current.resolveSlug(),
      resolveLabel: options.resolveLabel,
      sessionKey: () => latest.current.sessionKey(),
      noun: options.noun,
      readOnly: () => latest.current.readOnly?.() ?? false,
      sessionExtras: () => latest.current.sessionExtras?.() ?? {},
      onSession: (id, fresh) => latest.current.onSession?.(id, fresh),
      onAssistant:
        options.onAssistant &&
        ((raw) => latest.current.onAssistant?.(raw) ?? Promise.resolve(null)),
      onToolCall: (frame) => latest.current.onToolCall?.(frame),
      onDailyLimit: () => latest.current.onDailyLimit?.(),
      newSubmitId: options.newSubmitId,
      onUpdate: setState,
      onHandBack: (text) => setDraft((typed) => handedBack(text, typed)),
    })
  }
  const engine = session.current
  const archiveOnLeave = options.archiveOnLeave === true
  const handedOff = useRef(false)

  useEffect(() => {
    if (!archiveOnLeave) return
    const leave = () => {
      if (handedOff.current) engine.release()
      else if (engine.state().sessionId) engine.restart()
    }
    window.addEventListener('pagehide', leave)
    return () => {
      window.removeEventListener('pagehide', leave)
      leave()
    }
  }, [engine, archiveOnLeave])

  const stay = () => {
    handedOff.current = false
  }

  const send = () => {
    const text = draft.trim()
    if (!text || state.phase !== null) return
    stay()
    setDraft('')
    engine.send(text).catch(() => undefined)
  }

  return {
    state,
    draft,
    setDraft,
    send,
    stop: () => {
      stay()
      void engine.cancel()
    },
    restart: () => {
      stay()
      engine.restart()
    },
    handOff: () => {
      handedOff.current = true
    },
    answerQuestion: (answers: Record<string, string> | null) => {
      stay()
      return engine.answerQuestion(answers)
    },
    decideApproval: (decision: 'allow' | 'deny') => {
      stay()
      return engine.decideApproval(decision)
    },
  }
}

export type PreviewController = ReturnType<typeof usePreviewSession>
