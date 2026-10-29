import { Badge, Button } from '@keboola/design'
import { AppLink } from '../../patterns'
import type { LinkItem } from './api'

export function LinkRows({
  title,
  empty,
  rows,
  onRemove,
}: {
  title: string
  empty: string
  rows: LinkItem[]
  onRemove?: (row: LinkItem) => void
}) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <p className="tw:m-0 tw:font-semibold">
        {title} · {rows.length}
      </p>
      {rows.length === 0 ? (
        <p className="tw:m-0 tw:text-muted-foreground">{empty}</p>
      ) : (
        rows.map((row) => (
          <div key={`${row.kind}-${row.id}`} className="tw:flex tw:items-center tw:gap-2">
            <AppLink href={`/artifacts/${encodeURIComponent(row.id)}`}>{row.title}</AppLink>
            <Badge variant="pill" color="gray-inverse">
              {row.status === 'final' ? 'Final' : 'Draft'}
            </Badge>
            {row.source_version ? (
              <span className="tw:text-muted-foreground">v{row.source_version}</span>
            ) : null}
            {onRemove && (
              <Button
                variant="invisible"
                size="small"
                aria-label={`Remove link to ${row.title}`}
                onClick={() => onRemove(row)}
              >
                Remove
              </Button>
            )}
          </div>
        ))
      )}
    </div>
  )
}
