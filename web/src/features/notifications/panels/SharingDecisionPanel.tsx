import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError, unwrap } from '../../../api/errors'
import { OutcomeView, Timestamp } from '../../../patterns'
import { AgentAvatar } from '../../../patterns/AgentAvatar'
import { SHARING_PENDING } from '../../../patterns/sharing'
import type { NotificationItem } from '../api'
import { activityAt } from '../format'
import { PageLink } from '../PageLink'
import { agentHref, changeSharingHref } from './panelFor'
import { Quote } from './Quote'
import { sharingEvent } from './sharingEvent'

export interface SharingDecisionPanelProps {
  api: ApiClient
  item: NotificationItem
  agentId: string
  kind: string
  now: Date
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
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
  now,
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
  const wantsEveryone = wanted === 'everyone'
  const targetList = targets.data ?? []
  const named = targetList.filter((t) => t.name.toLowerCase() === wanted)
  const candidates = wantsEveryone
    ? targetList.filter((t) => t.is_everyone).slice(0, 1)
    : named.length
      ? named
      : targetList.filter((t) => (t.key ?? '').toLowerCase() === wanted)
  const targetIds = [...(wantsEveryone ? ['everyone'] : []), ...candidates.map((t) => t.id)]
  const declines = state.data?.declined ?? []
  const decline =
    declines.find((d) => targetIds.includes(d.group_id)) ??
    (wantsEveryone && declines.length === 1 ? declines[0] : undefined)
  const oneGroup = wantsEveryone || candidates.length === 1
  const matchIds =
    decline && !wantsEveryone
      ? [decline.group_id]
      : oneGroup
        ? [...targetIds, decline?.group_id ?? ''].filter(Boolean)
        : []
  const pending = matchIds.some((id) => (state.data?.pending_group_ids ?? []).includes(id))
  const shared = matchIds.some((id) => (state.data?.group_ids ?? []).includes(id))

  const dismiss = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: () => client.dismiss(agentId, decline?.group_id ?? ''),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: stateKey }),
  })

  let line: string | null = null
  if (event.type === 'declined' && state.isSuccess) {
    if (pending) line = `You asked again · ${SHARING_PENDING}`
    else if (shared) line = `${event.group} can use it now`
    else if (decline) line = 'Still declined'
  }
  const showQuote = event.type === 'declined' && decline !== undefined

  const declined = event.type === 'declined'
  const openAgent = (
    <PageLink
      item={item}
      href={agentHref(agentId)}
      primary
      onOpenPage={onOpenPage}
      onMarkRead={onMarkRead}
    >
      Open agent
    </PageLink>
  )
  const changeSharing = (
    <PageLink
      item={item}
      href={changeSharingHref(agentId)}
      primary={declined}
      onOpenPage={onOpenPage}
      onMarkRead={onMarkRead}
    >
      Change sharing…
    </PageLink>
  )

  return (
    <OutcomeView
      mark={<AgentAvatar seed={agentId} size={64} state={declined ? 'attention' : 'idle'} />}
      title={event.headline}
      description={
        <>
          {item.title} · <Timestamp value={activityAt(item)} now={now} />
        </>
      }
      actions={
        unavailable ? null : declined ? (
          <>
            {changeSharing}
            {decline && (
              <Button
                size="small"
                variant="secondary"
                disabled={dismiss.isPending}
                onClick={() => dismiss.mutate()}
              >
                Got it
              </Button>
            )}
          </>
        ) : event.type === 'removed' ? (
          openAgent
        ) : (
          <>
            {openAgent}
            {changeSharing}
          </>
        )
      }
      footnote={item.reason}
    >
      {showQuote || line || unavailable || dismiss.isError ? (
        <div className="tw:flex tw:flex-col tw:gap-3">
          {showQuote && <Quote>{decline.note?.trim() || 'No reason given'}</Quote>}
          {line && <p className="tw:m-0 tw:text-center tw:text-sm tw:text-foreground">{line}</p>}
          {unavailable && (
            <p className="tw:m-0 tw:text-center tw:text-sm tw:text-muted-foreground">
              This agent isn’t available any more.
            </p>
          )}
          {dismiss.isError && (
            <p className="tw:m-0 tw:text-center tw:text-sm tw:text-destructive" role="alert">
              Couldn’t save that. Try again.
            </p>
          )}
        </div>
      ) : null}
    </OutcomeView>
  )
}
