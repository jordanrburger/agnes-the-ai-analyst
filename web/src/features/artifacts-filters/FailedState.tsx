import { Button } from '@keboola/design'
import { StateView } from '../../patterns'

export function FailedState({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <StateView
      state="failed"
      message={message}
      action={
        <Button type="button" variant="secondary" onClick={onRetry}>
          Try again
        </Button>
      }
    />
  )
}
