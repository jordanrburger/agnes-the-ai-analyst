import { useCallback, useRef, useState } from 'react'
import { isBusy, type AskAnswer } from '../ask-dock/useAskThread'

export interface AgnesHoldLink {
  flush: () => Promise<boolean>
  reload: () => Promise<void>
  revision: () => number
}

export const notSaved = (brand: string) =>
  `Your latest typing isn’t saved yet, so ${brand} didn’t get this. Try again in a moment.`

export function useAgnesHold(link: { current: AgnesHoldLink }, brand: string) {
  const [held, setHeld] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const turn = useRef<{ from: AskAnswer | null } | null>(null)
  const answerRef = useRef<AskAnswer | null>(null)
  const release = useCallback(async () => {
    try {
      await link.current.reload()
    } finally {
      setHeld(false)
    }
  }, [link])
  const beforeAsk = useCallback(async () => {
    setNote(null)
    if (!(await link.current.flush())) {
      setNote(notSaved(brand))
      return false
    }
    turn.current = { from: answerRef.current }
    setHeld(true)
    return true
  }, [link, brand])
  const around = useCallback(
    async <T>(work: (revision: number) => Promise<T>): Promise<T> => {
      setNote(null)
      if (!(await link.current.flush())) throw new Error(notSaved(brand))
      setHeld(true)
      try {
        return await work(link.current.revision())
      } finally {
        await release()
      }
    },
    [link, brand, release],
  )
  const observe = useCallback(
    (answer: AskAnswer | null) => {
      answerRef.current = answer
      const waiting = turn.current
      if (!waiting || answer === waiting.from || isBusy(answer)) return
      turn.current = null
      void release()
    },
    [release],
  )
  return { held, note, beforeAsk, around, observe }
}
