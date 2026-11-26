import { Button, Card, Checkbox, Kbd, TextInput } from '@keboola/design'
import { useRef, useState, type KeyboardEvent } from 'react'
import { KeyHints, type KeyHint } from '../../patterns'
import {
  BAD_ANSWER_REASONS,
  COMMENT_MAX,
  TELL_ADMINS_DIGIT,
  toggledReason,
  type BadAnswer,
  type BadAnswerReason,
} from './badAnswer'
import { cardArmed, focusCard } from './quickFocus'
import { quickKey } from './quickKeys'
import { useQuickCardFocus } from './useQuickCardFocus'

const hints = (canFix: boolean): KeyHint[] => [
  { keys: [`1–${TELL_ADMINS_DIGIT}`], label: 'tick' },
  { keys: ['↵'], label: canFix ? 'send and fix' : 'send' },
  { keys: ['Esc'], label: 'close' },
]

export const QuickFeedbackCard = ({
  sending,
  canFix,
  onSend,
  onClose,
}: {
  sending: boolean
  canFix: boolean
  onSend: (detail: BadAnswer) => void
  onClose: () => void
}) => {
  const ref = useRef<HTMLDivElement | null>(null)
  const [reasons, setReasons] = useState<readonly BadAnswerReason[]>([])
  const [comment, setComment] = useState('')
  const [tellAdmins, setTellAdmins] = useState(false)
  useQuickCardFocus(ref)
  const send = (fix: boolean) => {
    if (!sending) onSend({ reasons, comment: comment.trim(), tellAdmins, fix: fix && canFix })
  }
  const toggle = (reason: BadAnswerReason) => setReasons(toggledReason(reasons, reason))

  const onKeyDownCapture = (event: KeyboardEvent<HTMLDivElement>) => {
    const key = quickKey(event.nativeEvent)
    if (key === null || sending) return
    const card = event.currentTarget
    if (key.kind === 'escape') {
      event.preventDefault()
      event.stopPropagation()
      if (key.fromField) focusCard(card, false)
      else onClose()
      return
    }
    if (key.kind === 'enter' && event.target instanceof HTMLButtonElement) return
    event.preventDefault()
    event.stopPropagation()
    if (!cardArmed(card)) return
    if (key.kind === 'enter') {
      send(true)
      return
    }
    const reason = BAD_ANSWER_REASONS[key.digit - 1]
    if (reason) toggle(reason.id)
    else if (key.digit === TELL_ADMINS_DIGIT) setTellAdmins(!tellAdmins)
  }

  return (
    <div
      ref={ref}
      data-quick-card=""
      aria-keyshortcuts="1 2 3 4 5 Enter Escape"
      onKeyDownCapture={onKeyDownCapture}
    >
      <div
        data-quick-focus=""
        tabIndex={-1}
        role="group"
        aria-label="What was wrong with this answer?"
        className="chat-quick-focus tw:p-0.5 tw:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-inset tw:focus-visible:ring-ring"
      >
        <Card bordered padding="medium">
          <div className="tw:flex tw:flex-col tw:gap-4">
            <p className="tw:m-0 tw:text-base tw:font-semibold">What was wrong?</p>
            <div
              role="group"
              aria-label="Reasons"
              className="tw:grid tw:grid-cols-1 tw:gap-2 tw:sm:grid-cols-2"
            >
              {BAD_ANSWER_REASONS.map((reason, index) => (
                <Checkbox
                  key={reason.id}
                  variant="boxed"
                  checked={reasons.includes(reason.id)}
                  onCheckedChange={() => toggle(reason.id)}
                  disabled={sending}
                >
                  <span className="tw:inline-flex tw:items-center tw:gap-2">
                    <Kbd aria-hidden>{index + 1}</Kbd>
                    {reason.label}
                  </span>
                </Checkbox>
              ))}
            </div>
            <TextInput
              value={comment}
              onValueChange={setComment}
              placeholder="Anything else? (optional)"
              maxLength={COMMENT_MAX}
              aria-label="What else was wrong"
              disabled={sending}
              testId="bad-answer-comment"
              onKeyDown={(event: KeyboardEvent<HTMLInputElement>) => {
                if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return
                event.preventDefault()
                send(true)
              }}
            />
            <Checkbox
              checked={tellAdmins}
              onCheckedChange={() => setTellAdmins(!tellAdmins)}
              disabled={sending}
            >
              <span className="tw:inline-flex tw:items-center tw:gap-2">
                <Kbd aria-hidden>{TELL_ADMINS_DIGIT}</Kbd>
                Also report it to the admins
              </span>
            </Checkbox>
            <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
              <div className="tw:flex-1">
                <KeyHints align="start" hints={hints(canFix)} />
              </div>
              <Button variant="invisible" size="small" disabled={sending} onClick={onClose}>
                Close
              </Button>
              <Button
                variant="secondary"
                size="small"
                disabled={sending}
                onClick={() => send(false)}
              >
                Send
              </Button>
              <Button
                size="small"
                disabled={sending || !canFix}
                disabledReason={
                  canFix ? undefined : 'Only the latest answer can be fixed, once the agent is idle'
                }
                isLoading={sending}
                onClick={() => send(true)}
              >
                Send and fix the answer
              </Button>
            </div>
          </div>
        </Card>
      </div>
    </div>
  )
}
