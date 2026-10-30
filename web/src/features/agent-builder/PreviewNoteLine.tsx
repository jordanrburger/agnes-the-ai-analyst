import { Button } from '@keboola/design'
import { Link } from '@tanstack/react-router'
import type { PreviewController } from './usePreviewSession'

export function PreviewNoteLine({
  controller,
  note,
  stale,
}: {
  controller: PreviewController
  note: string
  stale: boolean
}) {
  const { state, restart, handOff } = controller
  const restartable = !!state.sessionId || state.msgs.length > 0
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-2 tw:text-sm tw:text-muted-foreground">
      <span>{stale ? 'Configuration changed since this preview started.' : note}</span>
      {state.sessionId && (
        <Link to="/chat" search={{ session: state.sessionId }} onClick={handOff}>
          Open in full chat →
        </Link>
      )}
      {(restartable || stale) && (
        <Button variant="inline" onClick={restart}>
          Restart preview
        </Button>
      )}
    </div>
  )
}
