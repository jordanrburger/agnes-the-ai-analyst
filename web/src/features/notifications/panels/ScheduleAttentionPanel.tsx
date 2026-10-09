import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../../api/client'
import { StateView } from '../../../patterns'
import { agentSchedulesApi } from '../../agent-schedules/api'
import type { NotificationItem } from '../api'
import { PageLink } from '../PageLink'
import { bodyParts } from './panelFor'
import { Quote } from './Quote'

export interface ScheduleAttentionPanelProps {
  api: ApiClient
  item: NotificationItem
  scheduleId: string | null
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
}

const WRAP_STYLE = { padding: '20px 24px' } as const

export const SCHEDULES_ATTENTION_HREF = '/agents/schedules?show=attention'

export function scheduleHref(scheduleId: string): string {
  return `/agents/schedules#schedule-${encodeURIComponent(scheduleId)}`
}

export function scheduleHeadline(title: string, body: string | null | undefined): string {
  const event = bodyParts(body).event.toLowerCase()
  if (event.startsWith('asking')) return `${title} is asking you`
  if (event.startsWith('tool call')) return `${title} needs you`
  return `${title} failed`
}

/** The reason after `Run failed:` in the body, or the whole body when it has no prefix. */
function failureReason(body: string | null | undefined): string {
  const text = (body ?? '').trim()
  const match = /^Run failed:\s*(.*)$/is.exec(text)
  return (match?.[1] ?? text).trim()
}

export function ScheduleAttentionPanel({
  api,
  item,
  scheduleId,
  onOpenPage,
  onMarkRead,
}: ScheduleAttentionPanelProps) {
  const client = useMemo(() => agentSchedulesApi(api), [api])
  const bodyQuote = bodyParts(item.body).details.join(' · ')
  const schedules = useQuery({
    queryKey: ['inbox-schedule', scheduleId],
    queryFn: client.list,
    enabled: scheduleId !== null,
    retry: false,
  })
  const row =
    scheduleId === null ? null : (schedules.data?.data.find((s) => s.id === scheduleId) ?? null)
  const runId = row?.attention_run_ids[0] ?? null
  const run = useQuery({
    queryKey: ['inbox-schedule-run', scheduleId, runId],
    queryFn: () => client.getRun(row?.agent_slug ?? '', runId ?? ''),
    enabled: !bodyQuote && Boolean(row?.agent_slug) && runId !== null,
    retry: false,
  })
  const quote =
    bodyQuote || run.data?.error_message || run.data?.attention_reason || failureReason(item.body)
  const gone = scheduleId !== null && schedules.isSuccess && row === null
  return (
    <div className="tw:flex tw:flex-col tw:gap-4" style={WRAP_STYLE}>
      <h2
        className="tw:m-0 tw:text-foreground"
        style={{ fontSize: 20, lineHeight: '28px', fontWeight: 600 }}
      >
        {scheduleHeadline(item.title, item.body)}
      </h2>
      {quote && <Quote>{quote}</Quote>}
      {schedules.isError && (
        <StateView
          state="failed"
          message="The schedule couldn't be loaded."
          action={
            <Button size="small" variant="outline" onClick={() => void schedules.refetch()}>
              Try again
            </Button>
          }
        />
      )}
      {gone && (
        <p className="tw:text-sm tw:text-muted-foreground">This schedule doesn’t exist any more.</p>
      )}
      {scheduleId === null && (
        <div>
          <PageLink
            item={item}
            href={SCHEDULES_ATTENTION_HREF}
            primary={false}
            onOpenPage={onOpenPage}
            onMarkRead={onMarkRead}
          >
            Open schedules
          </PageLink>
        </div>
      )}
      {scheduleId !== null && !gone && !schedules.isError && (
        <div>
          <PageLink
            item={item}
            href={scheduleHref(scheduleId)}
            primary
            onOpenPage={onOpenPage}
            onMarkRead={onMarkRead}
          >
            Open schedule
          </PageLink>
        </div>
      )}
      {item.reason && <p className="tw:text-xs tw:text-muted-foreground">{item.reason}</p>}
    </div>
  )
}
