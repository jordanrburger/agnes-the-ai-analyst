import { Button, Tooltip } from '@keboola/design'
import { Phone } from '@keboola/design/icons'

export const CallButton = ({
  name,
  disabled,
  onCall,
}: {
  name: string
  disabled: boolean
  onCall: () => void
}) => (
  <Tooltip tooltip={`Call ${name}`}>
    <Button
      variant="invisible"
      size="small"
      aria-label={`Call ${name}`}
      disabled={disabled}
      onClick={onCall}
    >
      <Phone />
    </Button>
  </Tooltip>
)
