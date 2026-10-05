import { Button } from '@keboola/design'

export function TriggerSyncButton({
  triggering,
  onTrigger,
}: {
  triggering: boolean
  onTrigger: () => void
}) {
  return (
    <Button type="button" variant="primary" disabled={triggering} onClick={onTrigger}>
      {triggering ? 'Triggering…' : 'Trigger sync'}
    </Button>
  )
}
