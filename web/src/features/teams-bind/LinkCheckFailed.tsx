import { Button } from '@keboola/design'
import { StateView } from '../../patterns/StateView'

export function LinkCheckFailed({ onRetry }: { onRetry: () => void }) {
  return (
    <StateView
      state="failed"
      message="The Teams link could not be checked."
      action={
        <Button type="button" variant="secondary" size="small" onClick={onRetry}>
          Try again
        </Button>
      }
    />
  )
}
