import { Button, Checkbox, FormGroup, Label, TextInput } from '@keboola/design'
import { Trash2 } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError, placeErrors } from '../../api/errorMessages'
import { unwrap } from '../../api/errors'
import {
  CodeBlock,
  ConfirmAction,
  CopyValue,
  IconButton,
  IndexBody,
  StateView,
  StatusMark,
  Timestamp,
  type Column,
} from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { DETAIL_QUERY_KEY } from './keys'
import type { DataAppDetail } from './types'
import { useBrand } from '../../brand'
import type { components } from '../../api/schema'

type Alerts = components['schemas']['DataAppAlertsOut']
type Delivery = components['schemas']['DataAppDeliveryOut']
type AlertEvent = Alerts['settings']['events'][number]
type Webhook = Alerts['webhooks'][number]
type SlackChannel = Alerts['slack_channels'][number]
type TestResult = components['schemas']['DataAppTestResultOut']

const ALERTS_KEY = (slug: string) => ['data-app-alerts', slug]
const DELIVERIES_KEY = (slug: string) => ['data-app-alert-deliveries', slug]

const EVENTS: { id: AlertEvent; label: string }[] = [
  { id: 'deploy_succeeded', label: 'Deploy succeeded' },
  { id: 'deploy_failed', label: 'Deploy failed' },
  { id: 'app_error', label: 'App error' },
]
const EVENT_LABEL = new Map<string, string>([
  ...EVENTS.map((e) => [e.id, e.label] as const),
  ['test', 'Test alert'],
])
const channelLabels = (brand: string): Record<string, string> => ({
  bell: `${brand} bell`,
  telegram: 'Telegram',
  slack: 'Slack channel',
  webhook: 'Webhook',
})

const VERIFY_SNIPPET = `import hmac, hashlib

def is_valid(secret: str, raw_body: bytes, header: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header)`

function lastWord(last: { status: string; error?: string | null } | null | undefined): string {
  if (!last) return 'No delivery yet'
  return last.error ? `${last.status}: ${last.error}` : last.status
}

function StatusCell({ status, error }: { status: string; error?: string | null }) {
  if (status === 'failed')
    return <StatusMark tone="failed" label={error ? `Failed: ${error}` : 'Failed'} />
  const word = status.charAt(0).toUpperCase() + status.slice(1)
  return <span className="tw:text-muted-foreground">{error ? `${word}: ${error}` : word}</span>
}

export function AlertsSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const brand = useBrand()
  const channelLabel = channelLabels(brand.full)
  const queryClient = useQueryClient()
  const slug = app.slug
  const alerts = useQuery({
    queryKey: ALERTS_KEY(slug),
    queryFn: () => unwrap(api.GET('/api/data-apps/{slug}/alerts', { params: { path: { slug } } })),
    retry: false,
  })
  const deliveries = useQuery({
    queryKey: DELIVERIES_KEY(slug),
    queryFn: () =>
      unwrap(api.GET('/api/data-apps/{slug}/alerts/deliveries', { params: { path: { slug } } })),
    retry: false,
  })
  const [channel, setChannel] = useState('')
  const [url, setUrl] = useState('')
  const [secret, setSecret] = useState<string | null>(null)
  const [testResults, setTestResults] = useState<TestResult[] | null>(null)
  const [removingChannel, setRemovingChannel] = useState<SlackChannel | null>(null)
  const [removingHook, setRemovingHook] = useState<Webhook | null>(null)

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ALERTS_KEY(slug) }),
      queryClient.invalidateQueries({ queryKey: DELIVERIES_KEY(slug) }),
      queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(slug) }),
    ])
  const fail = (error: unknown) => toast.error(humanError(error))
  const CHANNEL_FIELDS = { channel: ['invalid_slack_channel'] }
  const HOOK_FIELDS = { url: ['webhook_url_not_allowed'] }

  const update = useMutation({
    mutationFn: (body: { events?: AlertEvent[]; bell?: boolean; telegram?: boolean }) =>
      unwrap(api.PUT('/api/data-apps/{slug}/alerts', { params: { path: { slug } }, body })),
    meta: { success: 'Alert settings saved.' },
    onSuccess: refresh,
    onError: fail,
  })
  const addChannel = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/data-apps/{slug}/alerts/slack-channels', {
          params: { path: { slug } },
          body: { channel },
        }),
      ),
    meta: { success: 'Slack channel added. Nothing was posted; use Send test to check it.' },
    onSuccess: () => {
      setChannel('')
      return refresh()
    },
    onError: (error) => {
      if (placeErrors(error, CHANNEL_FIELDS).rest) fail(error)
    },
  })
  const removeChannel = useMutation({
    mutationFn: (row: SlackChannel) =>
      unwrap(
        api.DELETE('/api/data-apps/{slug}/alerts/slack-channels/{channel_id}', {
          params: { path: { slug, channel_id: row.channel_id } },
        }),
      ),
    meta: { success: 'Slack channel removed.' },
    onSuccess: refresh,
    onError: fail,
  })
  const addHook = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/data-apps/{slug}/alerts/webhooks', {
          params: { path: { slug } },
          body: { url },
        }),
      ),
    meta: { success: 'Webhook added. Copy its signing secret now; it is not shown again.' },
    onSuccess: (created) => {
      setUrl('')
      setSecret(created.secret)
      return refresh()
    },
    onError: (error) => {
      if (placeErrors(error, HOOK_FIELDS).rest) fail(error)
    },
  })
  const removeHook = useMutation({
    mutationFn: (row: Webhook) =>
      unwrap(
        api.DELETE('/api/data-apps/{slug}/alerts/webhooks/{webhook_id}', {
          params: { path: { slug, webhook_id: row.id } },
        }),
      ),
    meta: { success: 'Webhook removed.' },
    onSuccess: refresh,
    onError: fail,
  })
  const sendTest = useMutation({
    mutationFn: () =>
      unwrap(api.POST('/api/data-apps/{slug}/alerts/test', { params: { path: { slug } } })),
    meta: { success: { inPlace: true } },
    onSuccess: (done) => {
      setTestResults(done.results)
      return refresh()
    },
    onError: fail,
  })

  const channelServer = placeErrors(addChannel.error, CHANNEL_FIELDS)
  const hookServer = placeErrors(addHook.error, HOOK_FIELDS)

  if (alerts.isPending) return <StateView state="loading" message="Loading alerts…" />
  if (alerts.isError)
    return (
      <StateView
        state="failed"
        message={humanError(alerts.error)}
        action={
          <Button variant="secondary" onClick={() => void alerts.refetch()}>
            Try again
          </Button>
        }
      />
    )
  const { settings, slack_channels: channels, webhooks, webhook_limit: limit } = alerts.data
  const toggleEvent = (id: AlertEvent, on: boolean) =>
    update.mutate({
      events: on ? [...settings.events, id] : settings.events.filter((e) => e !== id),
    })

  const channelColumns: Column<SlackChannel>[] = [
    { id: 'channel', header: 'Slack channel', cell: (c) => <code>{c.channel_id}</code> },
    { id: 'last', header: 'Last delivery', cell: (c) => lastWord(c.last_delivery) },
    {
      id: 'actions',
      header: '',
      cell: (c) => (
        <IconButton
          variant="secondary"
          size="small"
          label={`Remove Slack channel ${c.channel_id}`}
          onClick={() => setRemovingChannel(c)}
        >
          <Trash2 aria-hidden size={14} />
        </IconButton>
      ),
    },
  ]
  const hookColumns: Column<Webhook>[] = [
    { id: 'url', header: 'Webhook', cell: (h) => <code>{h.url}</code> },
    {
      id: 'state',
      header: 'State',
      cell: (h) =>
        h.active ? (
          'On'
        ) : (
          <StatusMark tone="stuck" label={`Off: ${h.disabled_reason ?? 'switched off'}`} />
        ),
    },
    { id: 'last', header: 'Last delivery', cell: (h) => lastWord(h.last_delivery) },
    {
      id: 'actions',
      header: '',
      cell: (h) => (
        <IconButton
          variant="secondary"
          size="small"
          label={`Remove webhook ${h.url}`}
          onClick={() => setRemovingHook(h)}
        >
          <Trash2 aria-hidden size={14} />
        </IconButton>
      ),
    },
  ]
  const logColumns: Column<Delivery>[] = [
    { id: 'when', header: 'When', cell: (d) => <Timestamp value={d.created_at} /> },
    { id: 'event', header: 'Event', cell: (d) => EVENT_LABEL.get(d.event) ?? d.event },
    {
      id: 'to',
      header: 'Send to',
      cell: (d) => (
        <>
          {channelLabel[d.channel] ?? d.channel}
          {d.target && d.channel === 'slack' ? (
            <>
              {' '}
              <code>{d.target}</code>
            </>
          ) : null}
        </>
      ),
    },
    {
      id: 'status',
      header: 'Result',
      cell: (d) => <StatusCell status={d.status} error={d.error} />,
    },
    { id: 'attempts', header: 'Tries', className: 'num', cell: (d) => d.attempts },
  ]
  const logRows = deliveries.data?.data ?? []

  return (
    <div className="tw:flex tw:flex-col tw:gap-6">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Alerts tell you, the owner of this app, when a deploy succeeds or fails and when the app
        errors. Collaborators and readers are not told.
      </p>

      <fieldset className="tw:m-0 tw:flex tw:flex-col tw:gap-2 tw:border-0 tw:p-0">
        <legend className="tw:mb-1 tw:text-sm tw:font-medium">Alert me when</legend>
        {EVENTS.map((e) => (
          <div key={e.id} className="tw:flex tw:items-center tw:gap-2">
            <Checkbox
              id={`dda-alert-${e.id}`}
              checked={settings.events.includes(e.id)}
              disabled={update.isPending}
              onCheckedChange={(checked) => toggleEvent(e.id, checked === true)}
            />
            <Label htmlFor={`dda-alert-${e.id}`}>{e.label}</Label>
          </div>
        ))}
      </fieldset>

      <fieldset className="tw:m-0 tw:flex tw:flex-col tw:gap-2 tw:border-0 tw:p-0">
        <legend className="tw:mb-1 tw:text-sm tw:font-medium">Send to</legend>
        <div className="tw:flex tw:items-center tw:gap-2">
          <Checkbox
            id="dda-alert-bell"
            checked={settings.bell}
            disabled={update.isPending}
            onCheckedChange={(checked) => update.mutate({ bell: checked === true })}
          />
          <Label htmlFor="dda-alert-bell">{brand.full} bell</Label>
        </div>
        {(settings.telegram_status === 'ready' || settings.telegram) && (
          <div className="tw:flex tw:items-center tw:gap-2">
            <Checkbox
              id="dda-alert-telegram"
              checked={settings.telegram}
              disabled={update.isPending}
              onCheckedChange={(checked) => update.mutate({ telegram: checked === true })}
            />
            <Label htmlFor="dda-alert-telegram">My Telegram</Label>
          </div>
        )}
      </fieldset>

      <div className="tw:flex tw:flex-col tw:gap-3">
        <h3 className="tw:m-0 tw:text-sm tw:font-medium">
          Slack channels ({pluralize(channels.length, 'channel')})
        </h3>
        <IndexBody
          columns={channelColumns}
          rows={channels}
          rowKey={(c) => c.channel_id}
          state={channels.length === 0 ? 'empty' : 'ready'}
          tableClassName="ds-table"
          messages={{ loading: 'Loading…', empty: 'No Slack channel yet. Add one below.' }}
          view="table"
        />
        <form
          className="tw:flex tw:flex-wrap tw:items-end tw:gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            addChannel.mutate()
          }}
        >
          <LeaveGuard dirty={channel.trim() !== ''} />
          <div className="tw:flex tw:min-w-64 tw:flex-1 tw:flex-col tw:gap-1">
            <FormGroup state={channelServer.at('channel') ? 'error' : 'default'}>
              <Label htmlFor="dda-alert-channel">Slack channel ID or link</Label>
              <TextInput
                id="dda-alert-channel"
                value={channel}
                onValueChange={(value) => {
                  setChannel(value)
                  if (addChannel.isError) addChannel.reset()
                }}
                placeholder="C0123456789 or a link to the channel"
              />
              {channelServer.at('channel') && (
                <FormGroup.Error role="alert">{channelServer.at('channel')}</FormGroup.Error>
              )}
            </FormGroup>
          </div>
          <Button
            type="submit"
            variant="secondary"
            disabled={addChannel.isPending}
            disabledReason={!channel.trim() ? 'Enter a channel ID or link.' : undefined}
          >
            Add Slack channel
          </Button>
        </form>
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Invite the {brand.full} bot to the channel first. Nothing is posted when you add it; Send
          test checks it.
        </p>
      </div>

      <div className="tw:flex tw:flex-col tw:gap-3">
        <h3 className="tw:m-0 tw:text-sm tw:font-medium">
          Webhooks ({webhooks.length} of {limit})
        </h3>
        <IndexBody
          columns={hookColumns}
          rows={webhooks}
          rowKey={(h) => h.id}
          state={webhooks.length === 0 ? 'empty' : 'ready'}
          tableClassName="ds-table"
          messages={{ loading: 'Loading…', empty: 'No webhook yet. Add one below.' }}
          view="table"
        />
        <form
          className="tw:flex tw:flex-wrap tw:items-end tw:gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            addHook.mutate()
          }}
        >
          <LeaveGuard dirty={url.trim() !== ''} />
          <div className="tw:flex tw:min-w-64 tw:flex-1 tw:flex-col tw:gap-1">
            <FormGroup state={hookServer.at('url') ? 'error' : 'default'}>
              <Label htmlFor="dda-alert-webhook-url">Webhook URL</Label>
              <TextInput
                id="dda-alert-webhook-url"
                value={url}
                onValueChange={(value) => {
                  setUrl(value)
                  if (addHook.isError) addHook.reset()
                }}
                placeholder="https://example.com/hooks/agnes"
              />
              {hookServer.at('url') && (
                <FormGroup.Error role="alert">{hookServer.at('url')}</FormGroup.Error>
              )}
            </FormGroup>
          </div>
          <Button
            type="submit"
            variant="secondary"
            disabled={addHook.isPending || webhooks.length >= limit}
            disabledReason={
              webhooks.length >= limit
                ? `An app can have ${limit} webhooks. Remove one first.`
                : !url.trim()
                  ? 'Enter an https address.'
                  : undefined
            }
          >
            Add webhook
          </Button>
        </form>
        {secret && (
          <div className="tw:flex tw:flex-col tw:gap-2">
            <CopyValue label="Signing secret (shown once)" value={secret} secret />
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              Every request carries an <code>x-agnes-signature</code> header: <code>sha256=</code>{' '}
              and the HMAC-SHA256 of the raw body with this secret. The body has no email address
              and no error text.
            </p>
            <CodeBlock code={VERIFY_SNIPPET} label="How to verify a webhook" />
            <Button variant="invisible" size="small" onClick={() => setSecret(null)}>
              I have copied the secret
            </Button>
          </div>
        )}
      </div>

      <div className="tw:flex tw:flex-col tw:gap-2">
        <div>
          <Button
            variant="secondary"
            disabled={sendTest.isPending}
            onClick={() => sendTest.mutate()}
          >
            Send test
          </Button>
        </div>
        {testResults && testResults.length === 0 && (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            Nothing to send to: turn on the {brand.full} bell or add a destination first.
          </p>
        )}
        {testResults?.map((r) => (
          <p key={`${r.channel}:${r.target ?? ''}`} className="tw:m-0 tw:text-sm">
            {channelLabel[r.channel] ?? r.channel}
            {r.target && r.channel === 'slack' ? ` ${r.target}` : ''}:{' '}
            <StatusCell status={r.status} error={r.error} />
          </p>
        ))}
      </div>

      <div className="tw:flex tw:flex-col tw:gap-2">
        <h3 className="tw:m-0 tw:text-sm tw:font-medium">Delivery log</h3>
        <IndexBody
          columns={logColumns}
          rows={logRows}
          rowKey={(d) => d.id}
          state={deliveries.isPending ? 'loading' : logRows.length === 0 ? 'empty' : 'ready'}
          tableClassName="ds-table"
          messages={{ loading: 'Loading…', empty: 'No alerts have been sent for this app yet.' }}
          view="table"
        />
      </div>

      <ConfirmAction
        open={removingChannel !== null}
        title={`Remove Slack channel ${removingChannel?.channel_id ?? ''}?`}
        body="This app's alerts stop going to that channel."
        confirmLabel="Remove"
        busyLabel="Removing…"
        busy={removeChannel.isPending}
        tone="danger"
        onCancel={() => setRemovingChannel(null)}
        onConfirm={() => {
          if (removingChannel) removeChannel.mutate(removingChannel)
          setRemovingChannel(null)
        }}
      />
      <ConfirmAction
        open={removingHook !== null}
        title={`Remove webhook ${removingHook?.url ?? ''}?`}
        body="Its signing secret is deleted and cannot be shown again. This cannot be undone."
        confirmLabel="Remove"
        busyLabel="Removing…"
        busy={removeHook.isPending}
        tone="danger"
        onCancel={() => setRemovingHook(null)}
        onConfirm={() => {
          if (removingHook) removeHook.mutate(removingHook)
          setRemovingHook(null)
        }}
      />
    </div>
  )
}
