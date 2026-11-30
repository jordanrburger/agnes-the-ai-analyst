import { Badge, Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError } from '../../../api/errors'
import { humanError } from '../../../api/errorMessages'
import { Note, OutcomeView, StateView, Timestamp } from '../../../patterns'
import { toast } from '../../../patterns/toast'
import { dataAppDetailApi } from '../../data-app-detail/api'
import { SIGNALS_QUERY_KEY } from '../../data-app-detail/keys'
import type { NotificationItem } from '../api'
import { InboxMark } from '../InboxMark'
import { PageLink } from '../PageLink'
import { isHandled } from '../state'
import { Unavailable } from './Unavailable'

export interface AppSignalPanelProps {
  api: ApiClient
  item: NotificationItem
  slug: string
  signalId: string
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

function appNameFrom(body: string | null | undefined, fallback: string): string {
  const name = (body ?? '').split(' · ')[0]?.trim()
  return name || fallback
}

export function AppSignalPanel({
  api,
  item,
  slug,
  signalId,
  now,
  onOpenPage,
  onMarkRead,
}: AppSignalPanelProps) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const key = SIGNALS_QUERY_KEY(slug)
  const state = useQuery({ queryKey: key, queryFn: () => client.signals(slug), retry: false })
  const handled = isHandled(item)
  const signal = state.data?.signals.find((s) => s.id === signalId)
  const kind = state.data?.kinds.find((k) => k.kind === signal?.kind)
  const appName = appNameFrom(item.body, slug)
  const stop = useMutation({
    meta: { errorShownInline: true },
    mutationFn: (kinds: string[]) => client.setSignalsFollow(slug, kinds),
    onSuccess: (data, kinds) => {
      queryClient.setQueryData(key, data)
      void queryClient.invalidateQueries({ queryKey: ['notifications'] })
      toast(`You no longer get ${kind?.label ?? 'these'} signals from ${appName}.`, 'success', {
        action: {
          label: 'Undo',
          onClick: () => {
            const back = new Set(kinds)
            if (signal) back.add(signal.kind)
            stop.mutate([...back])
          },
        },
      })
    },
    onError: (error) =>
      toast.error(`Couldn't change this setting. ${humanError(error)} Try again.`),
  })
  const start = useMutation({
    meta: { errorShownInline: true },
    mutationFn: () => client.deploy(slug, false),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: key })
      toast('Starting the app. This can take a minute.', 'success')
    },
    onError: (error) => toast.error(`Couldn't start the app. ${humanError(error)} Try again.`),
  })
  const mark = (
    <InboxMark
      kind={item.kind}
      targetType={item.target_type}
      size={44}
      classic={{ size: 64, glyph: 28, radius: 16 }}
    />
  )

  if (state.isPending) return <StateView state="loading" message="Loading the signal…" />
  if (state.isError) {
    const status = state.error instanceof ApiError ? state.error.status : 0
    if (status === 403 || status === 404) return <Unavailable />
    return (
      <StateView
        state="failed"
        message="The signal couldn't be loaded."
        action={
          <Button size="small" variant="secondary" onClick={() => void state.refetch()}>
            Try again
          </Button>
        }
      />
    )
  }

  const appState = state.data.app_state ?? ''
  const reachable = !appState || ['running', 'sleeping', 'deploying', 'linked'].includes(appState)
  const startNote =
    reachable || handled ? null : (
      <Note
        tone="warn"
        heading="The app isn’t running"
        actions={
          state.data.can_start && state.data.app_deployed
            ? [
                {
                  label: start.isPending ? 'Starting…' : 'Start the app',
                  onClick: () => start.mutate(),
                },
              ]
            : undefined
        }
      >
        {state.data.app_deployed
          ? 'It is stopped, so opening it won’t reach it until its owner or an admin starts it.'
          : 'It hasn’t been deployed yet, so there is nothing to open until its builder deploys it.'}
      </Note>
    )
  const severity = SEVERITY[signal?.severity ?? ''] ?? null
  const detail = signal?.body || item.body?.split(': ').slice(1).join(': ') || null
  const openHref = signal?.href ?? item.url ?? `/apps/view/${encodeURIComponent(slug)}`
  const following = new Set(state.data.following)
  const canStop = Boolean(signal && following.has(signal.kind)) && !handled
  const status = handled ? (
    <span>{item.resolution ?? 'The app no longer reports this.'}</span>
  ) : (
    <>
      {severity ? (
        <Badge variant="pill" color={severity.color}>
          {severity.label}
        </Badge>
      ) : null}
    </>
  )

  return (
    <OutcomeView
      mark={mark}
      title={signal?.title ?? item.title}
      description={
        <>
          {appName}
          {kind ? ` · ${kind.label}` : ''} · reported{' '}
          <Timestamp value={signal?.since ?? item.created_at} now={now} />
        </>
      }
      actions={
        <>
          <PageLink
            item={item}
            href={openHref}
            primary={Boolean(item.needs_you) && !handled}
            onOpenPage={onOpenPage}
            onMarkRead={onMarkRead}
          >
            {`Open ${appName}`}
          </PageLink>
          {canStop ? (
            <Button
              variant="invisible"
              size="small"
              disabled={stop.isPending}
              onClick={() => signal && stop.mutate([...following].filter((k) => k !== signal.kind))}
            >
              Stop these signals
            </Button>
          ) : null}
        </>
      }
      footnote={
        handled
          ? 'This item is closed. It stays here as a record.'
          : 'It stays in Needs you until the app stops reporting it. Stopping these signals removes them from your Inbox and Home; you can turn them back on in the Signals section of the app’s page.'
      }
    >
      <div className="tw:flex tw:flex-col tw:items-center tw:gap-3">
        {status}
        {detail ? <p className="tw:m-0 tw:max-w-prose tw:whitespace-pre-wrap">{detail}</p> : null}
        {startNote}
      </div>
    </OutcomeView>
  )
}
