import { Button } from '@keboola/design'

export const WorkingLine = ({
  text,
  canStop,
  stopping,
  onStop,
}: {
  text: string
  canStop: boolean
  stopping: boolean
  onStop: () => void
}) => (
  <div
    role="status"
    className="tw:flex tw:items-center tw:gap-3 tw:text-sm tw:text-muted-foreground"
  >
    <span>{text}</span>
    {canStop && (
      <Button variant="danger" size="small" disabled={stopping} onClick={onStop}>
        Stop
      </Button>
    )}
  </div>
)
