import { Button, ToolCallApproval } from '@keboola/design'
import {
  ASK_AGAIN_LABEL,
  ASK_AGAIN_WAITS,
  askAgainMessage,
  TIMED_OUT_LABEL,
  TIMED_OUT_MESSAGE,
} from './timedOutApproval'

export const TimedOutApprovalCard = ({
  title,
  onSend,
  disabled = false,
}: {
  title: string
  onSend?: (text: string) => void
  disabled?: boolean
}) => (
  <div className="tailwindcss-preflight">
    <ToolCallApproval
      status="timed-out"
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
            disabledReason={disabled ? ASK_AGAIN_WAITS : undefined}
            onClick={() => onSend(askAgainMessage(title))}
          >
            {ASK_AGAIN_LABEL}
          </Button>
        </div>
      )}
    </ToolCallApproval>
  </div>
)
