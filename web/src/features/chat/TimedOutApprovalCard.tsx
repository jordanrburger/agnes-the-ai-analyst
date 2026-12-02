import { ChatInlineNotice } from '../../patterns'
import { ASK_AGAIN_LABEL, ASK_AGAIN_WAITS, askAgainMessage, timedOutCopy } from './timedOutApproval'

export const TimedOutApprovalCard = ({
  title,
  onSend,
  disabled = false,
  disabledReason,
}: {
  title: string
  onSend?: (text: string) => void
  disabled?: boolean
  disabledReason?: string
}) => (
  <ChatInlineNotice
    tone="warn"
    action={
      onSend
        ? {
            label: ASK_AGAIN_LABEL,
            onClick: () => onSend(askAgainMessage(title)),
            disabledReason: disabled ? (disabledReason ?? ASK_AGAIN_WAITS) : undefined,
          }
        : undefined
    }
  >
    {timedOutCopy(title)}
  </ChatInlineNotice>
)
