import { Button } from '@keboola/design'
import type { DataPackageDetail } from './types'

export interface HeaderActionsProps {
  pkg: DataPackageDetail
  canChat: boolean
  pending: boolean
  onSubscribe: () => void
  onUnsubscribe: () => void
}

export function HeaderActions({
  pkg,
  canChat,
  pending,
  onSubscribe,
  onUnsubscribe,
}: HeaderActionsProps) {
  const ask = `Tell me about the ${pkg.name} data package — what can I analyze with it?`
  return (
    <>
      {pkg.effective_requirement !== 'required' &&
        (pkg.materialized ? (
          <Button type="button" variant="outline" disabled={pending} onClick={onUnsubscribe}>
            Remove local copy
          </Button>
        ) : !pkg.deliverable ? null : (
          <Button type="button" variant="primary" disabled={pending} onClick={onSubscribe}>
            Keep a local copy
          </Button>
        ))}
      {canChat && <a href={`/chat?q=${encodeURIComponent(ask)}`}>Ask Agnes</a>}
    </>
  )
}
