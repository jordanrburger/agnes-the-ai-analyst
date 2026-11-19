import { ChatInlineNotice } from '../../patterns'
import {
  ASK_AGAIN_WAITS,
  QUESTION_ASK_AGAIN_LABEL,
  askAgainQuestionMessage,
  timedOutQuestionCopy,
} from './timedOutApproval'

export const TimedOutQuestionCard = ({
  brand,
  questions,
  onSend,
  disabled = false,
  disabledReason,
}: {
  brand: string
  questions: readonly string[]
  onSend?: (text: string) => void
  disabled?: boolean
  disabledReason?: string
}) => (
  <ChatInlineNotice
    tone="warn"
    action={
      onSend
        ? {
            label: QUESTION_ASK_AGAIN_LABEL,
            onClick: () => onSend(askAgainQuestionMessage(questions)),
            disabledReason: disabled ? (disabledReason ?? ASK_AGAIN_WAITS) : undefined,
          }
        : undefined
    }
  >
    {timedOutQuestionCopy(brand)}
  </ChatInlineNotice>
)
