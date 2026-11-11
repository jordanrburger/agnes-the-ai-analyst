import { Button } from '@keboola/design'
import { formatNumber } from './numberFormat'

export interface LoadMoreProps {
  hasMore: boolean
  busy?: boolean
  onLoad: () => void
  label?: string
  busyLabel?: string
  shown?: { count: number; noun?: string }
}

export function LoadMore({
  hasMore,
  busy = false,
  onLoad,
  label = 'Load more',
  busyLabel = 'Loading more…',
  shown,
}: LoadMoreProps) {
  if (!hasMore && !shown) return null
  return (
    <div className="load-more">
      {shown ? (
        <span className="load-more__shown" role="status">
          {`${formatNumber(shown.count)}${shown.noun ? ` ${shown.noun}` : ''} shown`}
        </span>
      ) : null}
      {hasMore ? (
        <Button variant="secondary" disabled={busy} onClick={onLoad}>
          {busy ? busyLabel : label}
        </Button>
      ) : null}
    </div>
  )
}
