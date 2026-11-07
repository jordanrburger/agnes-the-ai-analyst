import { useRef, type KeyboardEvent, type ReactNode } from 'react'
import { KeyHints } from '../../patterns'
import { cardArmed } from './quickFocus'
import { approvalChoice, quickKey, type ApprovalChoice } from './quickKeys'
import { useQuickCardFocus } from './useQuickCardFocus'

export const QuickApprovalFrame = ({
  allowLabel,
  denyLabel,
  sending,
  onDecide,
  children,
}: {
  allowLabel: string
  denyLabel: string
  sending: boolean
  onDecide: (decision: ApprovalChoice) => void
  children: ReactNode
}) => {
  const ref = useRef<HTMLDivElement | null>(null)
  useQuickCardFocus(ref)
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const key = quickKey(event.nativeEvent)
    const choice = approvalChoice(key)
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
      tabIndex={-1}
      aria-keyshortcuts="1 2 Escape"
      onKeyDown={onKeyDown}
      className="tw:flex tw:flex-col tw:gap-1 tw:rounded-xl tw:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-ring"
    >
      {children}
      <KeyHints
        hints={[
          { keys: ['1'], label: allowLabel },
          { keys: ['2', 'Esc'], label: denyLabel },
        ]}
      />
    </div>
  )
}
