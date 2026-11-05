import { AppLink } from '../../../patterns/AppLink'
import { Button, Skeleton } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError } from '../../../api/errors'
import { OutcomeView, StateView, Timestamp } from '../../../patterns'
import type { NotificationItem } from '../api'
import { InboxMark } from '../InboxMark'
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

const ROLE_ABILITY: Record<string, string> = {
  reader: 'read',
  commenter: 'comment',
  editor: 'edit',
}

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
  const title = data.title || item.title
  const ability = role ? ROLE_ABILITY[role.toLowerCase()] : undefined
  const cover =
    data.cover_url && (data.cover_source === 'author' || data.cover_source === 'extracted')
      ? data.cover_url
      : null
  return (
    <OutcomeView
      markShape={cover ? 'thumb' : 'icon'}
      mark={
        cover ? (
          <img className="outcome-view__thumb" src={cover} alt="" data-artifact-cover="" />
        ) : (
          <InboxMark
            kind={item.kind}
            targetType={item.target_type}
            size={44}
            classic={{ size: 64, glyph: 28, radius: 16 }}
          />
        )
      }
      title={sharer ? `${sharer} shared ${title} with you` : `${title} is shared with you`}
      description={
        ability || data.updated_at ? (
          <>
            {ability ? `You can ${ability}` : null}
            {ability && data.updated_at ? ' · ' : null}
            {data.updated_at ? (
              <>
                {ability ? 'updated ' : 'Updated '}
                <Timestamp value={data.updated_at} now={now} />
              </>
            ) : null}
          </>
        ) : null
      }
      actions={
        <>
          {openUrl && (
            <Button asChild variant="primary" size="small">
              <AppLink
                href={openUrl}
                target="_blank"
                rel="noreferrer"
                onClick={() => onMarkRead(item)}
              >
                Open
              </AppLink>
            </Button>
          )}
          <Button variant={openUrl ? 'secondary' : 'primary'} size="small" onClick={onViewDetails}>
            View details
          </Button>
        </>
      }
    >
      {data.head_summary ? <p className="outcome-view__summary">{data.head_summary}</p> : null}
    </OutcomeView>
  )
}
