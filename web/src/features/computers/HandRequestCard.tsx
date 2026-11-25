import { useState } from 'react'
import { Note, type NoteAction } from '../../patterns'
import type { Computer } from './model'

export const HAND_HEADING = 'I need your hand'
export const HAND_PHONE_NOTE =
  'Sent to your phone too. The run waits here without compute, up to a day, and continues when you hand back.'
export const HAND_WAITING = 'Not now · waiting for your hand'

const storageKey = (computer: Computer) =>
  `agnes.hand-not-now.${computer.id}:${computer.hand_request?.requested_at ?? ''}`

function remembered(computer: Computer): boolean {
  try {
    return window.sessionStorage.getItem(storageKey(computer)) === '1'
  } catch {
    return false
  }
}

export function HandRequestCard({
  computer,
  onTake,
  blockedReason,
}: {
  computer: Computer
  onTake: () => void
  blockedReason?: string
}) {
  const [dismissed, setDismissed] = useState<string | null>(null)
  const request = computer.hand_request
  if (!computer.browser || !request || computer.held) return null
  const later = dismissed === storageKey(computer) || remembered(computer)
  const notNow = () => {
    try {
      window.sessionStorage.setItem(storageKey(computer), '1')
    } catch {
      void 0
    }
    setDismissed(storageKey(computer))
  }
  if (later)
    return (
      <Note tone="neutral">
        {HAND_WAITING}. {request.reason}
      </Note>
    )
  const actions: NoteAction[] = [
    ...(blockedReason ? [] : [{ label: 'Take control', onClick: onTake }]),
    { label: 'Not now', onClick: notNow },
  ]
  return (
    <Note tone="warn" heading={HAND_HEADING} actions={actions}>
      {request.reason}
      {blockedReason ? ` ${blockedReason}` : null} {HAND_PHONE_NOTE}
    </Note>
  )
}
