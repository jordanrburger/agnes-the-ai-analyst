import { Button } from '@keboola/design'
import { StateView } from '../../patterns'
import type { RefusalRetry } from './useWorkflowSession'

export function DesignerUnavailable({
  message,
  retry,
  onRetry,
}: {
  message: string
  retry: RefusalRetry
  onRetry: () => void
}) {
  if (retry === null) return <StateView state="blocked" message={message} />
  return (
    <StateView
      state={retry === 'limit' ? 'blocked' : 'failed'}
      message={message}
      action={
        <Button type="button" variant="secondary" size="small" onClick={onRetry}>
          Try again
        </Button>
      }
    />
  )
}
