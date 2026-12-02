import { Badge, Button } from '@keboola/design'
import type { ApiClient } from '../../../api/client'
import { ApiError } from '../../../api/errors'
import {
  FactList,
  OutcomeView,
  StateView,
  StatusMark,
  Timestamp,
  type Fact,
} from '../../../patterns'
import type { NotificationItem } from '../api'
import { InboxMark } from '../InboxMark'
import { PageLink } from '../PageLink'
import { isHandled } from '../state'
import {
  BLOCKS_CLOSE_WORD,
  amountText,
  flagAction,
  flagDocuments,
  reportName,
  type AgentFlag,
} from './agentFlagModel'
import { Unavailable } from './Unavailable'
import { useAgentFlag } from './useAgentFlag'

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
  const documents = flagDocuments(flag)
  const amounts = flag.amounts ?? []
  if (documents.length)
    out.push({
      label: documents.length > 1 ? 'Documents' : 'Document',
      value: documents.join(', '),
    })
  if (amounts.length)
    out.push({
      label: amounts.length > 1 ? 'Amounts' : 'Amount',
      value: amounts
        .map((amount) =>
          amount.document && documents.length > 1
            ? `${amountText(amount)} (${amount.document})`
            : amountText(amount),
        )
        .join(', '),
    })
  const report = reportName(flag)
  if (report) out.push({ label: 'Report', value: report })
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
  const state = useAgentFlag(api, flagId)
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
  const primary = flagAction(flag)
  const byline = [flag.check, flag.agent.name].filter(Boolean).join(' · ')
  return (
    <OutcomeView
      mark={mark}
      title={flag.title}
      description={
        <>
          {byline} · raised <Timestamp value={flag.created_at} now={now} />
        </>
      }
      actions={
        <>
          {primary ? (
            <PageLink
              item={item}
              href={primary.href}
              primary={Boolean(item.needs_you) && !handled}
              onOpenPage={onOpenPage}
              onMarkRead={onMarkRead}
            >
              {primary.label}
            </PageLink>
          ) : null}
          {flag.run_url ? (
            <PageLink
              item={item}
              href={flag.run_url}
              primary={!primary && Boolean(item.needs_you) && !handled}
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
          <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-center tw:gap-2">
            <Badge variant="pill" color={flag.kind === 'action' ? 'amber-inverse' : 'gray-inverse'}>
              {KIND_LABEL[flag.kind] ?? flag.kind}
            </Badge>
            {flag.blocks_close ? <StatusMark tone="needs-you" label={BLOCKS_CLOSE_WORD} /> : null}
          </div>
        )}
        {flag.body ? (
          <p className="tw:m-0 tw:max-w-prose tw:whitespace-pre-wrap">{flag.body}</p>
        ) : null}
        {shown.length ? <FactList facts={shown} layout="rows" /> : null}
      </div>
    </OutcomeView>
  )
}
