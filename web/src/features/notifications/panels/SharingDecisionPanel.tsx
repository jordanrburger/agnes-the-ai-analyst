import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError, unwrap } from '../../../api/errors'
import type { NotificationItem } from '../api'
import { PageLink } from '../PageLink'
import { Quote } from './Quote'
import { sharingEvent } from './sharingEvent'

export interface SharingDecisionPanelProps {
  api: ApiClient
  item: NotificationItem
  agentId: string
  kind: string
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
}

const WRAP_STYLE = { padding: '20px 24px' } as const

export function changeSharingHref(agentId: string): string {
  return `/agents?open=${encodeURIComponent(agentId)}&share=1`
}

function sharingApi(api: ApiClient) {
  return {
    state: (agentId: string) =>
      unwrap(
        api.GET('/api/sharing/{resource_type}/{resource_id}', {
          params: { path: { resource_type: 'agent', resource_id: agentId } },
        }),
      ),
    targets: () => unwrap(api.GET('/api/sharing/groups')),
    dismiss: (agentId: string, groupId: string) =>
      unwrap(
        api.POST('/api/sharing/{resource_type}/{resource_id}/declines/seen', {
          params: { path: { resource_type: 'agent', resource_id: agentId } },
          body: { group_id: groupId },
        }),
      ),
  }
}

export function SharingDecisionPanel({
  api,
  item,
  agentId,
  kind,
  onOpenPage,
  onMarkRead,
}: SharingDecisionPanelProps) {
  const client = useMemo(() => sharingApi(api), [api])
  const queryClient = useQueryClient()
  const event = sharingEvent(kind, item.title, item.body)
  const stateKey = ['inbox-sharing', agentId] as const
  const state = useQuery({ queryKey: stateKey, queryFn: () => client.state(agentId), retry: false })
  const targets = useQuery({
    queryKey: ['inbox-sharing-targets'],
    queryFn: client.targets,
    retry: false,
  })
  const unavailable =
    state.error instanceof ApiError && (state.error.status === 403 || state.error.status === 404)

  const wanted = (event.group ?? '').toLowerCase()
  // Everyone is named "Everyone" in the notice but "Everyone (workspace)" in the
  // groups API, and is keyed by the `everyone` sentinel in pending/shared lists
  // but by the carrier group id in declines. Match all three explicitly.
  const wantsEveryone = wanted === 'everyone'
  const targetList = targets.data ?? []
  const target = wantsEveryone
    ? targetList.find((t) => t.is_everyone)
    : targetList.find((t) => t.name.toLowerCase() === wanted)
  const targetIds = wantsEveryone ? ['everyone', target?.id ?? ''] : [target?.id ?? '']
  const declines = state.data?.declined ?? []
  const decline =
    declines.find((d) => targetIds.includes(d.group_id)) ??
    ((!target || wantsEveryone) && declines.length === 1 ? declines[0] : undefined)
  const matchIds = [...targetIds, decline?.group_id ?? ''].filter(Boolean)
  const pending = matchIds.some((id) => (state.data?.pending_group_ids ?? []).includes(id))
  const shared = matchIds.some((id) => (state.data?.group_ids ?? []).includes(id))

  const dismiss = useMutation({
    mutationFn: () => client.dismiss(agentId, decline?.group_id ?? ''),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: stateKey }),
  })

  let line: string | null = null
  if (event.type === 'declined' && state.isSuccess) {
    if (pending) line = 'You asked again · waiting for an admin'
    else if (shared) line = `${event.group} can use it now`
    else if (decline) line = 'Still declined'
  }
  const showQuote = event.type === 'declined' && decline !== undefined

  return (
    <div className="tw:flex tw:flex-col tw:gap-4" style={WRAP_STYLE}>
      <div className="tw:flex tw:flex-col tw:gap-1">
        <h2
          className="tw:m-0 tw:text-foreground"
          style={{ fontSize: 20, lineHeight: '28px', fontWeight: 600 }}
        >
          {event.headline}
        </h2>
        <p className="tw:text-sm tw:text-muted-foreground">{item.title}</p>
      </div>
      {showQuote && <Quote>{decline.note?.trim() || 'No reason given'}</Quote>}
      {line && <p className="tw:text-sm tw:text-foreground">{line}</p>}
      {unavailable ? (
        <p className="tw:text-sm tw:text-muted-foreground">This agent isn’t available any more.</p>
      ) : (
        <div className="tw:flex tw:flex-wrap tw:gap-2">
          <PageLink
            item={item}
            href={changeSharingHref(agentId)}
            primary
            onOpenPage={onOpenPage}
            onMarkRead={onMarkRead}
          >
            Change sharing…
          </PageLink>
          {event.type === 'declined' && decline && (
            <Button
              size="small"
              variant="outline"
              disabled={dismiss.isPending}
              onClick={() => dismiss.mutate()}
            >
              Dismiss
            </Button>
          )}
        </div>
      )}
      {dismiss.isError && (
        <p className="tw:text-sm tw:text-destructive" role="alert">
          Couldn’t dismiss this. Try again.
        </p>
      )}
      {item.reason && <p className="tw:text-xs tw:text-muted-foreground">{item.reason}</p>}
    </div>
  )
}
