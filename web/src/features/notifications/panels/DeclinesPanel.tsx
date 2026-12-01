import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError, unwrap } from '../../../api/errors'
import { OutcomeView, StateView, StatusMark, Timestamp } from '../../../patterns'
import { AgentAvatar } from '../../../patterns/AgentAvatar'
import type { NotificationItem } from '../api'
import { activityAt } from '../format'
import { PageLink } from '../PageLink'
import { isHandled } from '../state'
import { Quote } from './Quote'
import { changeSharingHref } from './panelFor'

export interface DeclinesPanelProps {
  api: ApiClient
  item: NotificationItem
  agentId: string
  now: Date
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
}

const EVERYONE = 'everyone'

function declinesApi(api: ApiClient) {
  return {
    state: (agentId: string) =>
      unwrap(
        api.GET('/api/sharing/{resource_type}/{resource_id}', {
          params: { path: { resource_type: 'agent', resource_id: agentId } },
        }),
      ),
    dismiss: (agentId: string, groupId: string) =>
      unwrap(
        api.POST('/api/sharing/{resource_type}/{resource_id}/declines/seen', {
          params: { path: { resource_type: 'agent', resource_id: agentId } },
          body: { group_id: groupId },
        }),
      ),
  }
}

export function DeclinesPanel({
  api,
  item,
  agentId,
  now,
  onOpenPage,
  onMarkRead,
}: DeclinesPanelProps) {
  const client = useMemo(() => declinesApi(api), [api])
  const queryClient = useQueryClient()
  const stateKey = ['inbox-sharing', agentId] as const
  const handled = isHandled(item)
  const state = useQuery({
    queryKey: stateKey,
    queryFn: () => client.state(agentId),
    retry: false,
    enabled: !handled,
  })
  const dismiss = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: (groupId: string) => client.dismiss(agentId, groupId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: stateKey })
      void queryClient.invalidateQueries({ queryKey: ['notifications'] })
    },
  })
  const unavailable =
    state.error instanceof ApiError && (state.error.status === 403 || state.error.status === 404)

  const declines = state.data?.declined ?? []
  const nameOf = (d: { group_id: string; group_name?: string | null }) =>
    d.group_name || (d.group_id === EVERYONE ? 'Everyone' : 'A group')

  if (handled)
    return (
      <OutcomeView
        mark={<AgentAvatar seed={agentId} size={64} />}
        title="Sharing declined"
        description={
          <>
            {item.title} · <Timestamp value={activityAt(item)} now={now} />
          </>
        }
        footnote={item.reason}
      >
        <div className="tw:flex tw:flex-col tw:items-center tw:gap-4">
          {item.body ? (
            <p className="tw:m-0 tw:text-center tw:text-sm tw:text-muted-foreground">{item.body}</p>
          ) : null}
          <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:justify-center tw:gap-x-2">
            <StatusMark tone="ready" label="Handled" />
            {item.resolution ? (
              <span className="tw:text-sm tw:text-muted-foreground">{item.resolution}</span>
            ) : null}
          </span>
        </div>
      </OutcomeView>
    )
  if (state.isPending) return <StateView state="loading" message="Loading the declines…" />
  const only = declines.length === 1 ? declines[0] : undefined
  const headline = only
    ? `${only.decided_by_name || 'An admin'} declined sharing with ${nameOf(only)}`
    : declines.length > 1
      ? `Sharing declined for ${declines.length} groups`
      : 'Sharing declined'

  return (
    <OutcomeView
      mark={<AgentAvatar seed={agentId} size={64} state="attention" />}
      title={headline}
      description={
        <>
          {item.title} · <Timestamp value={activityAt(item)} now={now} />
        </>
      }
      actions={
        unavailable ? null : (
          <>
            <PageLink
              item={item}
              href={changeSharingHref(agentId)}
              primary
              onOpenPage={onOpenPage}
              onMarkRead={onMarkRead}
            >
              Change sharing…
            </PageLink>
            {only && (
              <Button
                size="small"
                variant="secondary"
                disabled={dismiss.isPending}
                onClick={() => dismiss.mutate(only.group_id)}
              >
                Got it
              </Button>
            )}
          </>
        )
      }
      footnote={item.reason}
    >
      <div className="tw:flex tw:flex-col tw:gap-4">
        {state.isError && !unavailable && (
          <p className="tw:m-0 tw:text-center tw:text-sm tw:text-foreground" role="alert">
            Couldn’t load the declines. Open Share to see them.
          </p>
        )}
        {state.isSuccess && declines.length === 0 && (
          <p className="tw:m-0 tw:text-center tw:text-sm tw:text-foreground">
            Nothing left to do here. You asked again or marked it as seen.
          </p>
        )}
        {unavailable && (
          <p className="tw:m-0 tw:text-center tw:text-sm tw:text-muted-foreground">
            This agent isn’t available any more.
          </p>
        )}
        {only &&
          (only.note?.trim() ? (
            <Quote>{only.note.trim()}</Quote>
          ) : (
            <p className="tw:m-0 tw:text-center tw:text-sm tw:text-muted-foreground">
              No reason given.
            </p>
          ))}
        {declines.length > 1 && (
          <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-4 tw:p-0">
            {declines.map((d) => (
              <li key={d.group_id} className="tw:flex tw:flex-col tw:gap-2">
                <p className="tw:m-0 tw:text-sm tw:font-semibold tw:text-foreground">{nameOf(d)}</p>
                <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
                  {d.decided_by_name || 'An admin'}
                  {d.decided_at ? (
                    <>
                      {' · '}
                      <Timestamp value={d.decided_at} now={now} />
                    </>
                  ) : null}
                </p>
                {d.note?.trim() ? (
                  <Quote>{d.note.trim()}</Quote>
                ) : (
                  <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">No reason given.</p>
                )}
                <div>
                  <Button
                    size="small"
                    variant="secondary"
                    disabled={dismiss.isPending}
                    onClick={() => dismiss.mutate(d.group_id)}
                  >
                    Got it
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        )}
        {dismiss.isError && (
          <p className="tw:m-0 tw:text-center tw:text-sm tw:text-destructive" role="alert">
            Couldn’t save that. Try again.
          </p>
        )}
      </div>
    </OutcomeView>
  )
}
