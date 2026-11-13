import { useRef, useState } from 'react'
import { ConfirmAction } from '../../patterns'
import { ownedGroupRefusal } from '../admin-users/refusals'
import { OWNED_TERM } from './groups'

export function useConfirmOwned() {
  const [asking, setAsking] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const answer = useRef<((confirmed: boolean) => void) | null>(null)

  const ask = (message: string) =>
    new Promise<boolean>((resolve) => {
      answer.current = resolve
      setAsking(message)
    })

  const settle = (confirmed: boolean) => {
    if (confirmed) setBusy(true)
    else setAsking(null)
    answer.current?.(confirmed)
    answer.current = null
  }

  const confirmable = async (call: (confirmOwned: boolean) => Promise<unknown>) => {
    try {
      await call(false)
      return true
    } catch (error) {
      const message = ownedGroupRefusal(error)
      if (message === null) throw error
      if (!(await ask(message))) return false
      try {
        await call(true)
      } finally {
        setBusy(false)
        setAsking(null)
      }
      return true
    }
  }

  const dialog = (
    <ConfirmAction
      open={asking !== null}
      title={`Change an ${OWNED_TERM.toLowerCase()} group?`}
      body={asking ?? undefined}
      confirmLabel="Continue"
      tone="primary"
      busy={busy}
      busyLabel="Saving…"
      onCancel={() => settle(false)}
      onConfirm={() => settle(true)}
    />
  )

  return { confirmable, dialog }
}
