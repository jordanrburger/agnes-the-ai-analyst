import { Badge, Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../../api/client'
import { ApiError, unwrap } from '../../../api/errors'
import type { components } from '../../../api/schema'
import { FactList, OutcomeView, StateView, Timestamp, type Fact } from '../../../patterns'
import type { NotificationItem } from '../api'
import { InboxMark } from '../InboxMark'
import { PageLink } from '../PageLink'
import { isHandled } from '../state'
import { Unavailable } from './Unavailable'

type AgentFlag = components['schemas']['FlagOut']

export const AGENT_FLAG_QUERY_KEY = (flagId: string) => ['agent-flag', flagId] as const

export interface AgentFlagPanelProps {
  api: ApiClient
  item: NotificationItem
  flagId: string
  now: Date
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
}

const KIND_LABEL: Record<string, string> = { finding: 'Finding', action: 'Action for you' }

function facts(flag: AgentFlag): Fact[] {
  const out: Fact[] = []
  if (flag.document_number) out.push({ label: 'Document', value: flag.document_number })
  if (flag.report) out.push({ label: 'Report', value: flag.report })
  if (flag.line) out.push({ label: 'Line', value: flag.line })
  const to = flag.to.type === 'group' ? flag.to.name : (flag.to.name ?? flag.to.email)
  if (to) out.push({ label: flag.to.type === 'group' ? 'For the group' : 'For', value: to })
  return out
}

export function AgentFlagPanel({
  api,
  item,
  flagId,
  now,
  onOpenPage,
  onMarkRead,
}: AgentFlagPanelProps) {
  const state = useQuery({
    queryKey: AGENT_FLAG_QUERY_KEY(flagId),
    queryFn: () =>
      unwrap(api.GET('/api/v1/agent-flags/{flag_id}', { params: { path: { flag_id: flagId } } })),
    retry: false,
  })
  const mark = (
    <InboxMark
      kind={item.kind}
      targetType={item.target_type}
      size={44}
      classic={{ size: 64, glyph: 28, radius: 16 }}
    />
  )

  if (state.isPending) return <StateView state="loading" message="Loading the flag…" />
  if (state.isError) {
    const status = state.error instanceof ApiError ? state.error.status : 0
    if (status === 403 || status === 404) return <Unavailable />
    return (
      <StateView
        state="failed"
        message="The flag couldn't be loaded."
        action={
          <Button size="small" variant="secondary" onClick={() => void state.refetch()}>
            Try again
          </Button>
        }
      />
    )
  }

  const flag = state.data
  const handled = isHandled(item) || flag.state === 'resolved'
  const shown = facts(flag)
  return (
    <OutcomeView
      mark={mark}
      title={flag.title}
      description={
        <>
          {flag.agent.name} · raised <Timestamp value={flag.created_at} now={now} />
        </>
      }
      actions={
        <>
          {flag.link ? (
            <PageLink
              item={item}
              href={flag.link}
              primary={Boolean(item.needs_you) && !handled}
              onOpenPage={onOpenPage}
              onMarkRead={onMarkRead}
            >
              Open the page
            </PageLink>
          ) : null}
          {flag.run_url ? (
            <PageLink
              item={item}
              href={flag.run_url}
              primary={!flag.link && Boolean(item.needs_you) && !handled}
              onOpenPage={onOpenPage}
              onMarkRead={onMarkRead}
            >
              Open the agent’s run
            </PageLink>
          ) : null}
        </>
      }
      footnote={
        handled
          ? 'This item is closed. It stays here as a record.'
          : 'It stays in Needs you until the agent sees the problem is gone and closes it.'
      }
    >
      <div className="tw:flex tw:flex-col tw:items-center tw:gap-3">
        {handled ? (
          <span>{flag.resolution ?? item.resolution ?? 'The agent closed this.'}</span>
        ) : (
          <Badge variant="pill" color={flag.kind === 'action' ? 'amber-inverse' : 'gray-inverse'}>
            {KIND_LABEL[flag.kind] ?? flag.kind}
          </Badge>
        )}
        {flag.body ? (
          <p className="tw:m-0 tw:max-w-prose tw:whitespace-pre-wrap">{flag.body}</p>
        ) : null}
        {shown.length ? <FactList facts={shown} layout="rows" /> : null}
      </div>
    </OutcomeView>
  )
}
