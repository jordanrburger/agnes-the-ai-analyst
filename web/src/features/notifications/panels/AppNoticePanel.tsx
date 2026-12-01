import { Badge, Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError } from '../../../api/errors'
import { humanError } from '../../../api/errorMessages'
import { Note, OutcomeView, StateView, Timestamp } from '../../../patterns'
import { toast } from '../../../patterns/toast'
import { dataAppDetailApi } from '../../data-app-detail/api'
import { DETAIL_QUERY_KEY } from '../../data-app-detail/keys'
import { startLastWorking } from '../../data-app-detail/lastWorking'
import type { NotificationItem } from '../api'
import { InboxMark } from '../InboxMark'
import { PageLink } from '../PageLink'
import { isHandled } from '../state'
import { Unavailable } from './Unavailable'

export interface AppNoticePanelProps {
  api: ApiClient
  item: NotificationItem
  slug: string
  now: Date
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
}

const SEVERITY: Record<
  string,
  { label: string; color: 'orange-inverse' | 'amber-inverse' | 'gray-inverse' }
> = {
  critical: { label: 'Critical', color: 'orange-inverse' },
  warning: { label: 'Warning', color: 'amber-inverse' },
  info: { label: 'For your information', color: 'gray-inverse' },
}

const REACHABLE = ['running', 'sleeping', 'deploying', 'linked']

const HEAD = /^(.*?) · (info|warning|critical)(?:: |$)/s

export function parts(
  body: string | null | undefined,
  name: string | null | undefined,
): { app: string; severity: string; detail: string } {
  const text = body ?? ''
  const known = name ? `${name} · ` : ''
  if (known && text.startsWith(known)) {
    const rest = text.slice(known.length)
    const match = /^(info|warning|critical)(?:: |$)/.exec(rest)
    if (match) {
      return { app: name ?? '', severity: match[1] ?? '', detail: rest.slice(match[0].length) }
    }
  }
  const match = HEAD.exec(text)
  if (!match) return { app: '', severity: '', detail: text }
  return { app: match[1] ?? '', severity: match[2] ?? '', detail: text.slice(match[0].length) }
}

export function AppNoticePanel({
  api,
  item,
  slug,
  now,
  onOpenPage,
  onMarkRead,
}: AppNoticePanelProps) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const key = DETAIL_QUERY_KEY(slug)
  const app = useQuery({ queryKey: key, queryFn: () => client.get(slug), retry: false })
  const start = useMutation({
    meta: { errorShownInline: true },
    mutationFn: () => startLastWorking(client, slug, app.data?.deployed_sha),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: key })
      toast('Starting the version that was live. This can take a minute.', 'success')
    },
    onError: (error) => toast.error(`Couldn't start the app. ${humanError(error)} Try again.`),
  })
  const handled = isHandled(item)
  const { app: appName, severity: severityKey, detail } = parts(item.body, app.data?.name)
  const severity = SEVERITY[severityKey] ?? null
  const mark = (
    <InboxMark
      kind={item.kind}
      targetType={item.target_type}
      size={44}
      classic={{ size: 64, glyph: 28, radius: 16 }}
    />
  )

  if (app.isPending) return <StateView state="loading" message="Loading the notification…" />
  const stored = (
    <OutcomeView
      mark={mark}
      title={item.title}
      description={
        <>
          {appName || slug} · sent <Timestamp value={item.created_at} now={now} />
        </>
      }
      footnote={
        handled
          ? 'This item is closed. It stays here as a record.'
          : 'The app is not available to you, so this is the message it sent.'
      }
    >
      <div className="tw:flex tw:flex-col tw:items-center tw:gap-3">
        {handled ? <span>{item.resolution ?? 'The app closed this.'}</span> : null}
        {detail ? <p className="tw:m-0 tw:max-w-prose tw:whitespace-pre-wrap">{detail}</p> : null}
      </div>
    </OutcomeView>
  )
  if (app.isError) {
    const status = app.error instanceof ApiError ? app.error.status : 0
    if (status === 403 || (status === 404 && handled)) return stored
    if (status === 404) return <Unavailable />
    return (
      <StateView
        state="failed"
        message="The notification couldn't be loaded."
        action={
          <Button size="small" variant="secondary" onClick={() => void app.refetch()}>
            Try again
          </Button>
        }
      />
    )
  }
  if (item.target_id && app.data.id && !item.target_id.startsWith(`${app.data.id}:`)) return stored

  const name = appName || app.data.name || slug
  const running = REACHABLE.includes(app.data.state ?? '')
  const deployed = Boolean(app.data.deployed_sha)
  const canStart = Boolean(app.data.can_edit) && deployed
  const note =
    running || handled ? null : (
      <Note
        tone="warn"
        heading="The app isn’t running"
        actions={
          canStart
            ? [
                {
                  label: start.isPending ? 'Starting…' : 'Start the app',
                  onClick: () => start.mutate(),
                },
              ]
            : undefined
        }
      >
        {deployed
          ? 'It is stopped, so opening it won’t reach it until its owner or an admin starts it.'
          : 'It hasn’t been deployed yet, so there is nothing to open until its builder deploys it.'}
      </Note>
    )

  return (
    <OutcomeView
      mark={mark}
      title={item.title}
      description={
        <>
          {name} · sent <Timestamp value={item.created_at} now={now} />
        </>
      }
      actions={
        <PageLink
          item={item}
          href={item.url ?? `/apps/view/${encodeURIComponent(slug)}`}
          primary={Boolean(item.needs_you) && !handled}
          onOpenPage={onOpenPage}
          onMarkRead={onMarkRead}
        >
          {`Open ${name}`}
        </PageLink>
      }
      footnote={
        handled
          ? 'This item is closed. It stays here as a record.'
          : item.needs_you
            ? 'It stays in Needs you until the app closes it.'
            : null
      }
    >
      <div className="tw:flex tw:flex-col tw:items-center tw:gap-3">
        {handled ? (
          <span>{item.resolution ?? 'The app closed this.'}</span>
        ) : severity ? (
          <Badge variant="pill" color={severity.color}>
            {severity.label}
          </Badge>
        ) : null}
        {detail ? <p className="tw:m-0 tw:max-w-prose tw:whitespace-pre-wrap">{detail}</p> : null}
        {note}
      </div>
    </OutcomeView>
  )
}
