import { useCallback, useRef, useState } from 'react'
import { isBusy, type AskAnswer } from '../ask-dock/useAskThread'

export interface AgnesHoldLink {
  flush: () => Promise<boolean>
  reload: (marks?: boolean) => Promise<void>
  revision: () => number
}

export const notSaved = (brand: string) =>
  `Your latest typing isn’t saved yet, so ${brand} didn’t get this. Try again in a moment.`

export const holdWords = (brand: string) => `${brand} is editing. You can type again in a moment.`

export const changesPage = (tool: string) =>
  tool.includes('artifact_edit') || tool.includes('artifact_working_copy_restore')

export function useAgnesHold(link: { current: AgnesHoldLink }, brand: string) {
  const [held, setHeld] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const turn = useRef<{ from: AskAnswer | null; holding: boolean } | null>(null)
  const answerRef = useRef<AskAnswer | null>(null)
  const release = useCallback(
    async (marks: boolean) => {
      try {
        await link.current.reload(marks)
      } finally {
        setHeld(false)
      }
    },
    [link],
  )
  const beforeAsk = useCallback(async () => {
    setNote(null)
    if (!(await link.current.flush())) {
      setNote(notSaved(brand))
      return false
    }
    turn.current = { from: answerRef.current, holding: false }
    return true
  }, [link, brand])
  const onTool = useCallback(
    (tool: string) => {
      const waiting = turn.current
      if (!waiting || waiting.holding || !changesPage(tool)) return
      waiting.holding = true
      setHeld(true)
      void link.current.flush()
    },
    [link],
  )
  const around = useCallback(
    async <T>(work: (revision: number) => Promise<T>): Promise<T> => {
      setNote(null)
      if (!(await link.current.flush())) throw new Error(notSaved(brand))
      setHeld(true)
      try {
        return await work(link.current.revision())
      } finally {
        await release(false)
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
      if (waiting.holding) void release(true)
      else void link.current.reload(true)
    },
    [link, release],
  )
  return { held, note, beforeAsk, onTool, around, observe }
}
