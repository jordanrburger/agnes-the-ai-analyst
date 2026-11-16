import { Button, ToolCallApproval } from '@keboola/design'
import {
  ASK_AGAIN_LABEL,
  askAgainMessage,
  TIMED_OUT_LABEL,
  TIMED_OUT_MESSAGE,
} from './timedOutApproval'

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
  <div className="tailwindcss-preflight">
    <ToolCallApproval
      status="cancelled"
      statusLabel={TIMED_OUT_LABEL}
      statusMessage={TIMED_OUT_MESSAGE}
      title={title}
    >
      {onSend && (
        <div>
          <Button
            variant="secondary"
            size="small"
            disabled={disabled}
            disabledReason={disabled ? disabledReason : undefined}
            onClick={() => onSend(askAgainMessage(title))}
          >
            {ASK_AGAIN_LABEL}
          </Button>
        </div>
      )}
    </ToolCallApproval>
  </div>
)
