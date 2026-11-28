import { PlanApproval } from '@keboola/design'
import { useRef, useState, type FocusEvent, type KeyboardEvent } from 'react'
import { KeyHints } from '../../patterns'
import { AnswerMarkdown } from './AnswerMarkdown'
import { PLAN_COPY, planHints, planStepCount } from './planCopy'
import { cardArmed, focusCard } from './quickFocus'
import { planChoice, quickKey } from './quickKeys'
import { useQuickCardFocus } from './useQuickCardFocus'

const press = (card: HTMLElement, testId: string) =>
  card.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`)?.click()

export const QuickPlanCard = ({
  title,
  plan,
  sending,
  onDecide,
}: {
  title: string
  plan: string
  sending: boolean
  onDecide: (decision: 'allow' | 'deny', change?: string) => void
}) => {
  const ref = useRef<HTMLDivElement | null>(null)
  const [editing, setEditing] = useState(false)
  useQuickCardFocus(ref)

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const key = quickKey(event.nativeEvent)
    const choice = planChoice(key)
    if (choice === null || sending) return
    const card = event.currentTarget
    event.preventDefault()
    event.stopPropagation()
    if (key?.kind === 'escape' && key.fromField) {
      press(card, 'plan-cancel-button')
      focusCard(card, false)
      return
    }
    if (key?.kind !== 'escape' && !cardArmed(card)) return
    if (choice === 'start') onDecide('allow')
    else if (choice === 'change') press(card, 'plan-request-changes-button')
    else onDecide('deny')
  }
  const trackEditing = (event: FocusEvent<HTMLDivElement>) =>
    setEditing(event.currentTarget.querySelector('textarea') === document.activeElement)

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
        aria-keyshortcuts="1 2 3 Escape"
        className="tw:rounded-xl tw:p-0.5 tw:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-inset tw:focus-visible:ring-ring"
      >
        <PlanApproval
          status="pending"
          title={title}
          stepCount={planStepCount(plan) || undefined}
          planBody={<AnswerMarkdown text={plan} streaming={false} />}
          defaultExpanded
          isSubmitting={sending}
          onApprove={() => onDecide('allow')}
          onRequestChanges={(change) => onDecide('deny', change)}
          onClose={() => onDecide('deny')}
          {...PLAN_COPY}
        />
      </div>
      <div className="chat-decision-hints">
        <KeyHints align="start" hints={planHints(editing)} />
      </div>
    </div>
  )
}
