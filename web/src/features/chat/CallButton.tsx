import { Button, Tooltip } from '@keboola/design'
import { Phone } from '@keboola/design/icons'

export const CallButton = ({
  name,
  disabledReason,
  onCall,
}: {
  name: string
  disabledReason?: string
  onCall: () => void
}) => (
  <Tooltip tooltip={disabledReason ? undefined : `Call ${name}`}>
    <Button
      variant="invisible"
      size="small"
      aria-label={`Call ${name}`}
      disabledReason={disabledReason}
      onClick={onCall}
    >
      <Phone />
    </Button>
  </Tooltip>
)
