import { Button, Skeleton } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError } from '../../../api/errors'
import { FactList, StateView, type Fact } from '../../../patterns'
import type { NotificationItem } from '../api'
import { relativeTime } from '../format'
import { artifactPanelApi } from './api'
import { bodyParts } from './panelFor'
import { Unavailable } from './Unavailable'

export interface SharePanelProps {
  api: ApiClient
  item: NotificationItem
  artifactId: string
  openUrl: string | null
  now: Date
  onMarkRead: (item: NotificationItem) => void
  onViewDetails: () => void
}

const WRAP_STYLE = { padding: '20px 24px' } as const

export function SharePanel({
  api,
  item,
  artifactId,
  openUrl,
  now,
  onMarkRead,
  onViewDetails,
}: SharePanelProps) {
  const client = useMemo(() => artifactPanelApi(api), [api])
  const artifact = useQuery({
    queryKey: ['inbox-share-artifact', artifactId],
    queryFn: () => client.artifact(artifactId),
    retry: false,
  })
  const [sharer, role] = bodyParts(item.body).details

  if (artifact.isPending) {
    return (
      <div role="status" aria-busy="true" aria-label="Loading" style={WRAP_STYLE}>
        <Skeleton height="lg" />
      </div>
    )
  }
  if (artifact.isError) {
    const status = artifact.error instanceof ApiError ? artifact.error.status : 0
    if (status === 403 || status === 404) return <Unavailable />
    return (
      <StateView
        state="failed"
        message="The artifact couldn't be loaded."
        action={
          <Button size="small" variant="secondary" onClick={() => void artifact.refetch()}>
            Try again
          </Button>
        }
      />
    )
  }
  const data = artifact.data
  const updated = data.updated_at
  const facts: Fact[] = [
    ...(sharer ? [{ label: 'Shared by', value: sharer }] : []),
    ...(role ? [{ label: 'Your role', value: role }] : []),
    ...(updated
      ? [
          {
            label: 'Updated',
            value: (
              <time dateTime={updated} title={new Date(updated).toLocaleString()}>
                {relativeTime(updated, now)}
              </time>
            ),
          },
        ]
      : []),
  ]
  return (
    <div className="tw:flex tw:flex-col tw:gap-4" style={WRAP_STYLE}>
      <div className="tw:flex tw:flex-col tw:gap-1">
        <h2
          className="tw:m-0 tw:text-foreground"
          style={{ fontSize: 20, lineHeight: '28px', fontWeight: 600 }}
        >
          {data.title || item.title}
        </h2>
        <p className="tw:text-sm tw:text-muted-foreground">
          {sharer ? `${sharer} shared this with you` : 'Shared with you'}
        </p>
      </div>
      {data.head_summary && <p className="tw:text-sm tw:text-foreground">{data.head_summary}</p>}
      {facts.length > 0 && <FactList facts={facts} />}
      <div className="tw:flex tw:flex-wrap tw:gap-2">
        {openUrl && (
          <Button asChild variant="primary" size="small">
            <a href={openUrl} target="_blank" rel="noreferrer" onClick={() => onMarkRead(item)}>
              Open
            </a>
          </Button>
        )}
        <Button variant={openUrl ? 'secondary' : 'primary'} size="small" onClick={onViewDetails}>
          View details
        </Button>
      </div>
    </div>
  )
}
