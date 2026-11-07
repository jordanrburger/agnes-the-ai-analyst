import { useRef, type KeyboardEvent, type ReactNode } from 'react'
import { KeyHints } from '../../patterns'
import { cardArmed } from './quickFocus'
import type { ApprovalChoice } from './model'
import { approvalChoice, quickKey } from './quickKeys'
import { useQuickCardFocus } from './useQuickCardFocus'

export const QuickApprovalFrame = ({
  allowLabel,
  sessionLabel,
  denyLabel,
  sending,
  onDecide,
  children,
}: {
  allowLabel: string
  sessionLabel?: string
  denyLabel: string
  sending: boolean
  onDecide: (decision: ApprovalChoice) => void
  children: ReactNode
}) => {
  const ref = useRef<HTMLDivElement | null>(null)
  useQuickCardFocus(ref)
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const key = quickKey(event.nativeEvent)
    const choice = approvalChoice(key, sessionLabel !== undefined)
    if (choice === null) return
    event.preventDefault()
    event.stopPropagation()
    if (sending || (key?.kind !== 'escape' && !cardArmed(event.currentTarget))) return
    onDecide(choice)
  }
  return (
    <div
      ref={ref}
      data-quick-card=""
      onKeyDown={onKeyDown}
      className="tw:flex tw:flex-col tw:gap-1"
    >
      <div
        data-quick-focus=""
        tabIndex={-1}
        aria-keyshortcuts={sessionLabel ? '1 2 3 Escape' : '1 2 Escape'}
        className="tw:rounded-xl tw:p-0.5 tw:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-inset tw:focus-visible:ring-ring"
      >
        {children}
      </div>
      <KeyHints
        align="start"
        hints={
          sessionLabel
            ? [
                { keys: ['1'], label: allowLabel },
                { keys: ['2'], label: sessionLabel },
                { keys: ['3', 'Esc'], label: denyLabel },
              ]
            : [
                { keys: ['1'], label: allowLabel },
                { keys: ['2', 'Esc'], label: denyLabel },
              ]
        }
      />
    </div>
  )
}
