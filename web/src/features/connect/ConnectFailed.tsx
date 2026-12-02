import { Button } from '@keboola/design'
import { StateView } from '../../patterns'

export function ConnectFailed({ onRetry }: { onRetry: () => void }) {
  return (
    <StateView
      state="failed"
      message="Couldn't load the setup."
      action={<Button onClick={onRetry}>Try again</Button>}
    />
  )
}
