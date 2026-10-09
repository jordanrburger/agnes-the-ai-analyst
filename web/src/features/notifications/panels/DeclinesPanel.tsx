import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError, unwrap } from '../../../api/errors'
import { StateView } from '../../../patterns'
import type { NotificationItem } from '../api'
import { relativeTime } from '../format'
import { PageLink } from '../PageLink'
import { Quote } from './Quote'
import { changeSharingHref } from './SharingDecisionPanel'

export interface DeclinesPanelProps {
  api: ApiClient
  item: NotificationItem
  agentId: string
  now: Date
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
}

const WRAP_STYLE = { padding: '20px 24px' } as const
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

/** The owner's one Needs-you item per agent: every group an admin declined
 *  that they have not acted on yet, read live from the agent's sharing state
 *  (the same list the Share dialog shows), each with its reason and its own
 *  Dismiss. Asking again happens in Share. */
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
  const state = useQuery({ queryKey: stateKey, queryFn: () => client.state(agentId), retry: false })
  const dismiss = useMutation({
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

  if (state.isPending) return <StateView state="loading" message="Loading the declines…" />
  const only = declines.length === 1 ? declines[0] : undefined
  const headline = only
    ? `${only.decided_by_name || 'An admin'} declined sharing with ${nameOf(only)}`
    : declines.length > 1
      ? `Sharing declined for ${declines.length} groups`
      : 'Sharing declined'

  return (
    <div className="tw:flex tw:flex-col tw:gap-4" style={WRAP_STYLE}>
      <div className="tw:flex tw:flex-col tw:gap-1">
        <h2
          className="tw:m-0 tw:text-foreground"
          style={{ fontSize: 20, lineHeight: '28px', fontWeight: 600 }}
        >
          {headline}
        </h2>
        <p className="tw:text-sm tw:text-muted-foreground">{item.title}</p>
      </div>
      {state.isError && !unavailable && (
        <p className="tw:text-sm tw:text-foreground" role="alert">
          Couldn’t load the declines. Open Share to see them.
        </p>
      )}
      {state.isSuccess && declines.length === 0 && (
        <p className="tw:text-sm tw:text-foreground">
          Nothing left to act on. You asked again or dismissed it.
        </p>
      )}
      {declines.length > 0 && (
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-4 tw:p-0">
          {declines.map((d) => (
            <li key={d.group_id} className="tw:flex tw:flex-col tw:gap-2">
              {declines.length > 1 && (
                <p className="tw:m-0 tw:text-sm tw:font-semibold tw:text-foreground">{nameOf(d)}</p>
              )}
              <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
                {d.decided_by_name || 'An admin'}
                {d.decided_at ? ` · ${relativeTime(d.decided_at, now)}` : ''}
              </p>
              {d.note?.trim() ? (
                <Quote>{d.note.trim()}</Quote>
              ) : (
                <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">No reason given.</p>
              )}
              <div>
                <Button
                  size="small"
                  variant="outline"
                  disabled={dismiss.isPending}
                  onClick={() => dismiss.mutate(d.group_id)}
                >
                  Dismiss
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}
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
