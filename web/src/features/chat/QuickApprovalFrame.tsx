import { useRef, useState, type FocusEvent, type KeyboardEvent, type ReactNode } from 'react'
import { KeyHints, type KeyHint } from '../../patterns'
import { ClarifyOwnAnswer } from './ClarifyOwnAnswer'
import { CHANGE_EDITING_HINTS } from './planCopy'
import { cardArmed, focusCard } from './quickFocus'
import type { ApprovalChoice } from './model'
import { approvalChoice, changeDigit, quickKey } from './quickKeys'
import { useQuickCardFocus } from './useQuickCardFocus'

export const CHANGE_PLACEHOLDER = 'Something else… for example: use the 2025 table'

export const QuickApprovalFrame = ({
  allowLabel,
  sessionLabel,
  denyLabel,
  sending,
  onDecide,
  onChangeRequest,
  children,
}: {
  allowLabel: string
  sessionLabel?: string
  denyLabel: string
  sending: boolean
  onDecide: (decision: ApprovalChoice) => void
  onChangeRequest?: (change: string) => void
  children: ReactNode
}) => {
  const ref = useRef<HTMLDivElement | null>(null)
  const changeRef = useRef<HTMLInputElement | null>(null)
  const [change, setChange] = useState('')
  const [editing, setEditing] = useState(false)
  useQuickCardFocus(ref)
  const sessionAllowed = sessionLabel !== undefined
  const digit = changeDigit(sessionAllowed)
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const key = quickKey(event.nativeEvent)
    if (onChangeRequest && key?.kind === 'escape' && key.fromField) {
      event.preventDefault()
      event.stopPropagation()
      focusCard(event.currentTarget, false)
      return
    }
    const choice = approvalChoice(key, sessionAllowed, onChangeRequest !== undefined)
    if (choice === null) return
    event.preventDefault()
    event.stopPropagation()
    if (sending || (key?.kind !== 'escape' && !cardArmed(event.currentTarget))) return
    if (choice === 'change') changeRef.current?.focus()
    else onDecide(choice)
  }
  const sendChange = () => {
    const text = change.trim()
    if (text && !sending) onChangeRequest?.(text)
  }
  const trackEditing = (event: FocusEvent<HTMLDivElement>) =>
    setEditing(changeRef.current !== null && event.target === changeRef.current)
  const hints: KeyHint[] = editing
    ? CHANGE_EDITING_HINTS
    : [
        { keys: ['1'], label: allowLabel },
        ...(sessionLabel ? [{ keys: ['2'], label: sessionLabel }] : []),
        { keys: [sessionLabel ? '3' : '2', 'Esc'], label: denyLabel },
      ]
  return (
    <div
      ref={ref}
      data-quick-card=""
      onKeyDown={onKeyDown}
      onFocusCapture={trackEditing}
      onBlurCapture={() => setEditing(false)}
      className="tw:flex tw:flex-col tw:gap-1"
    >
      <div
        data-quick-focus=""
        tabIndex={-1}
        aria-keyshortcuts={[
          '1',
          '2',
          ...(sessionAllowed ? ['3'] : []),
          ...(onChangeRequest ? [String(digit)] : []),
          'Escape',
        ].join(' ')}
        className="tw:rounded-xl tw:p-0.5 tw:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-inset tw:focus-visible:ring-ring"
      >
        {children}
      </div>
      {onChangeRequest && (
        <ClarifyOwnAnswer
          inputRef={changeRef}
          digit={digit}
          value={change}
          disabled={sending}
          onChange={setChange}
          onConfirm={sendChange}
          placeholder={CHANGE_PLACEHOLDER}
          testId="approval-change-request"
        />
      )}
      <div className="chat-decision-hints">
        <KeyHints align="start" hints={hints} />
      </div>
    </div>
  )
}
