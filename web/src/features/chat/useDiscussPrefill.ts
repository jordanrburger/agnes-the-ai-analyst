import { useEffect, useRef, useState, type MutableRefObject } from 'react'
import { toast } from '../../patterns/toast'
import { cleanTitle, STARTER_PROMPT } from './artifactTarget'

export type PrefillSpec =
  | { kind: 'starter'; chatId: string }
  | { kind: 'fold'; chatId: string; text: string; label: string }
  | { kind: 'action'; chatId: string; text: string; label: string; agent: string }

interface Job {
  spec: PrefillSpec
  gen: number
}

interface FoldNote {
  chatId: string
  label: string
  text: string
  gen: number
}

interface ActionNoteState {
  chatId: string
  label: string
  agent: string
}

const ACTION_BUSY =
  'The message box already has text, so the task was not added. Open the action again to retry.'

const raisesKeyboard = () =>
  window.matchMedia?.('(hover: none) and (pointer: coarse)').matches === true

export interface PrefillOptions {
  chatId: string | null
  ready: boolean
  hasTurns: boolean
  turnInFlight: boolean
  value: string
  setValue: (text: string) => void
  touched: MutableRefObject<number>
  skipStarter: boolean
  focus: () => void
}

export const useDiscussPrefill = ({
  chatId,
  ready,
  hasTurns,
  turnInFlight,
  value,
  setValue,
  touched,
  skipStarter,
  focus,
}: PrefillOptions) => {
  const pending = useRef<Job | null>(null)
  const [version, setVersion] = useState(0)
  const [fold, setFold] = useState<FoldNote | null>(null)
  const [action, setAction] = useState<ActionNoteState | null>(null)

  const queue = (spec: PrefillSpec, gen: number) => {
    pending.current = { spec, gen }
    setVersion((current) => current + 1)
  }

  useEffect(() => {
    const job = pending.current
    if (!job || job.spec.chatId !== chatId || !ready) return
    pending.current = null
    const { spec } = job
    if (hasTurns || turnInFlight || touched.current !== job.gen) return
    if (value.trim()) {
      if (spec.kind === 'action') toast.warning(ACTION_BUSY)
      return
    }
    if (spec.kind === 'starter' && skipStarter) return
    const text = spec.kind === 'starter' ? STARTER_PROMPT : spec.text
    setValue(text)
    if (!raisesKeyboard()) focus()
    if (spec.kind === 'fold') {
      setFold({
        chatId: spec.chatId,
        label: cleanTitle(spec.label),
        text: text.trim(),
        gen: touched.current,
      })
    }
    if (spec.kind === 'action') {
      setAction({ chatId: spec.chatId, label: spec.label, agent: spec.agent })
    }
  }, [chatId, ready, hasTurns, turnInFlight, value, skipStarter, setValue, focus, touched, version])

  const foldLabel =
    fold && fold.chatId === chatId && fold.gen === touched.current && value.trim() === fold.text
      ? fold.label
      : null
  const actionNote =
    action && action.chatId === chatId && !hasTurns && !turnInFlight ? action : null

  return { queue, foldLabel, actionNote }
}
