import { Button, Checkbox, FormGroup, Label, Switch, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import type { ApiClient } from '../../../api/client'
import type { components } from '../../../api/schema'
import {
  AppLink,
  ConfirmAction,
  KpiTiles,
  ListRow,
  OverflowMenu,
  SidePanelSection,
  StateView,
  relativeAgo,
} from '../../../patterns'
import { toast } from '../../../patterns/toast'
import { WatchChannelDialog, WebhookGuideDialog } from '../../artifacts-filters/WatchChannelDialog'

type Reads = components['schemas']['ArtifactReadsResponse']
type Webhook = components['schemas']['ArtifactWebhook']
type Watch = components['schemas']['ArtifactWatch']

const HINT = 'tw:m-0 tw:text-sm tw:text-muted-foreground'

function detailText(error: unknown, fallback: string): string {
  const d = (error as { detail?: unknown } | undefined)?.detail
  if (typeof d === 'string') return d
  if (d && typeof d === 'object' && 'message' in d)
    return String((d as { message: unknown }).message)
  return fallback
}

async function call<T>(
  run: Promise<{ data?: unknown; error?: unknown; response: Response }>,
  fallback: string,
): Promise<T> {
  const { data, error, response } = await run
  if (error || !response.ok) throw new Error(detailText(error, fallback))
  return data as T
}

export function AnalyticsSection({
  api,
  id,
  enabled,
}: {
  api: ApiClient
  id: string
  enabled: boolean
}) {
  const switchId = useId()
  const queryClient = useQueryClient()
  const [on, setOn] = useState(enabled)
  const reads = useQuery({
    queryKey: ['artifact-viewer', id, 'reads'],
    queryFn: () =>
      call<Reads>(
        api.GET('/api/artifacts/{artifact_id}/reads', {
          params: { path: { artifact_id: id } },
        } as never),
        'Could not load who opened it',
      ),
  })
  const toggle = useMutation({
    mutationFn: (next: boolean) =>
      call(
        api.PATCH('/api/artifacts/{artifact_id}', {
          params: { path: { artifact_id: id } },
          body: { readership_enabled: next },
        } as never),
        'Could not change the recording setting',
      ),
    onMutate: (next) => setOn(next),
    onSuccess: (_r, next) => {
      toast.success(next ? 'Recording turned on' : 'Recording turned off')
      void queryClient.invalidateQueries({ queryKey: ['artifact-viewer', id] })
    },
    onError: (e, next) => {
      setOn(!next)
      toast.error(e instanceof Error ? e.message : 'Could not change the recording setting')
    },
  })
  const s = reads.data?.summary
  const readers = reads.data?.readers ?? []
  return (
    <SidePanelSection
      title="Who opened it"
      description="Applies at once, without Save. Reads are recorded only while this is on: who opened the artifact and which version, at most once per reader every 15 minutes. Visitors of a public link are counted without a name."
      end={
        <span className="tw:flex tw:items-center tw:gap-2">
          <Label htmlFor={switchId} className="tw:sr-only">
            Record who opens this artifact
          </Label>
          <Switch
            id={switchId}
            size="small"
            checked={on}
            disabled={toggle.isPending}
            onCheckedChange={(v) => toggle.mutate(v)}
          />
        </span>
      }
    >
      {reads.isPending ? (
        <StateView state="loading" message="Loading who opened it…" />
      ) : reads.isError ? (
        <StateView state="failed" message="Could not load who opened it." />
      ) : (
        <>
          <KpiTiles
            label="Opens"
            columns={2}
            tiles={[
              { label: 'Total opens', value: s?.total ?? 0 },
              { label: 'Unique readers', value: s?.unique_readers ?? 0 },
              { label: 'Anonymous opens', value: s?.anonymous ?? 0 },
              {
                label: 'Last opened',
                value: s?.last_read_at ? relativeAgo(String(s.last_read_at)) : 'Never',
              },
            ]}
          />
          {readers.length === 0 ? (
            <p className={HINT}>
              {on
                ? 'Nobody has opened this artifact since recording was turned on.'
                : 'Recording is off. Turn it on to see who opens this artifact.'}
            </p>
          ) : (
            <>
              {!on && (
                <p className={HINT}>
                  Recording is off — these numbers stop growing until you turn it back on.
                </p>
              )}
              {readers.map((r, i) => (
                <ListRow
                  key={r.user_id ?? `anon-${i}`}
                  interactive={false}
                  title={r.anonymous ? 'Public link, no sign-in' : r.name || r.email || 'Someone'}
                  sub={[
                    r.version_number ? `v${r.version_number}` : null,
                    `${r.opens} open${r.opens === 1 ? '' : 's'}`,
                    r.last_read_at ? relativeAgo(r.last_read_at) : null,
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                />
              ))}
            </>
          )}
        </>
      )}
    </SidePanelSection>
  )
}

const EVENTS = [
  { value: 'version', label: 'New version' },
  { value: 'comment', label: 'Comment' },
  { value: 'read', label: 'Read' },
  { value: 'expiry', label: 'Expiry (timed by the reminder under Lifecycle)' },
]

const EVENT_WORD: Record<string, string> = {
  version: 'New version',
  comment: 'Comment',
  read: 'Read',
  expiry: 'Expiry',
}

const eventWords = (events: string[] | null | undefined) =>
  (events ?? []).map((e) => EVENT_WORD[e] ?? e).join(', ')

export function NotificationsSection({
  api,
  id,
  title,
  manager,
  trashed,
}: {
  api: ApiClient
  id: string
  title: string
  manager: boolean
  trashed: boolean
}) {
  const urlId = useId()
  const queryClient = useQueryClient()
  const path = { artifact_id: id }
  const key = ['artifact-viewer', id, 'notifications']
  const lists = useQuery({
    queryKey: key,
    queryFn: async () => {
      const [webhooks, watches] = await Promise.all([
        manager
          ? call<{ data?: Webhook[] }>(
              api.GET('/api/artifacts/{artifact_id}/webhooks', { params: { path } } as never),
              'Could not load webhooks',
            )
          : Promise.resolve({ data: [] as Webhook[] }),
        call<{ data?: Watch[] }>(
          api.GET('/api/artifacts/{artifact_id}/watches', { params: { path } } as never),
          'Could not load watches',
        ),
      ])
      return { webhooks: webhooks.data ?? [], watches: watches.data ?? [] }
    },
  })
  const refresh = () => queryClient.invalidateQueries({ queryKey: key })
  const [url, setUrl] = useState('')
  const [events, setEvents] = useState<string[]>(['version', 'comment'])
  const [secret, setSecret] = useState<string | null>(null)
  const [watching, setWatching] = useState(false)
  const [removing, setRemoving] = useState<
    { kind: 'webhook'; item: Webhook } | { kind: 'watch'; item: Watch } | null
  >(null)
  const test = useMutation({
    mutationFn: async (target: { url?: string; webhookId?: string; channelId?: string }) => {
      const run = target.webhookId
        ? api.POST('/api/artifacts/{artifact_id}/webhooks/{webhook_id}/test', {
            params: { path: { ...path, webhook_id: target.webhookId } },
            body: {},
          } as never)
        : target.channelId
          ? api.POST('/api/me/artifact-watch-channels/{channel_id}/test', {
              params: { path: { channel_id: target.channelId } },
              body: {},
            } as never)
          : api.POST('/api/artifacts/{artifact_id}/webhooks/test-url', {
              params: { path },
              body: { url: target.url },
            } as never)
      return call<{
        ok?: boolean
        status_code?: number | null
        elapsed_ms?: number | null
        error?: string | null
      }>(run, 'Test failed')
    },
    onSuccess: (r) =>
      r.ok === false
        ? toast.error(`Test failed — ${r.error ?? `HTTP ${r.status_code ?? '?'}`}`)
        : toast.success(
            `Test delivered${r.status_code ? ` — HTTP ${r.status_code}` : ''}${r.elapsed_ms ? ` in ${r.elapsed_ms} ms` : ''}`,
          ),
    onError: (e) => toast.error(e instanceof Error ? e.message : 'Test failed'),
  })
  const add = useMutation({
    mutationFn: () =>
      call<Webhook>(
        api.POST('/api/artifacts/{artifact_id}/webhooks', {
          params: { path },
          body: { url: url.trim(), events },
        } as never),
        'Could not add the webhook',
      ),
    meta: { errorShownInline: true },
    onSuccess: (w) => {
      setUrl('')
      setSecret(w.secret ?? null)
      void refresh()
    },
  })
  const remove = useMutation({
    mutationFn: (r: NonNullable<typeof removing>) =>
      r.kind === 'webhook'
        ? call(
            api.DELETE('/api/artifacts/{artifact_id}/webhooks/{webhook_id}', {
              params: { path: { ...path, webhook_id: r.item.id } },
            } as never),
            'Could not remove it',
          )
        : call(
            api.DELETE('/api/artifacts/{artifact_id}/watches/{watch_id}', {
              params: { path: { ...path, watch_id: r.item.id } },
            } as never),
            'Could not remove it',
          ),
    onSuccess: (_r, r) => {
      toast.success(r.kind === 'webhook' ? 'Webhook removed' : 'Stopped watching')
      setRemoving(null)
      void refresh()
    },
    onError: (e) => toast.error(e instanceof Error ? e.message : 'Could not remove it'),
  })
  const webhooks = lists.data?.webhooks ?? []
  const watches = lists.data?.watches ?? []
  return (
    <SidePanelSection
      title={manager ? 'Notifications and webhooks' : 'Watch this artifact'}
      description={
        manager
          ? 'Tell a system — or your own agent — when something happens to this artifact. Only you and the other managers see these.'
          : 'Hear about new versions and comments. Only you see this.'
      }
    >
      {lists.isPending ? (
        <StateView state="loading" message="Loading…" />
      ) : lists.isError ? (
        <StateView state="failed" message="Could not load notifications." />
      ) : webhooks.length + watches.length === 0 ? (
        <p className={HINT}>
          {manager
            ? 'Nothing yet — send changes to a URL or to your agent below.'
            : 'You are not watching this artifact yet.'}
        </p>
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-1">
          {webhooks.map((w) => (
            <ListRow
              key={`w-${w.id}`}
              interactive={false}
              title={w.url ?? 'URL'}
              sub={[
                'URL',
                eventWords(w.events),
                w.auth_header_name ? `Auth header: ${w.auth_header_name}` : null,
              ]
                .filter(Boolean)
                .join(' · ')}
              note={
                w.active === false
                  ? 'Disabled'
                  : w.failures
                    ? `${w.failures} failed deliveries in a row`
                    : undefined
              }
              noteTone={w.active === false ? 'warning' : 'danger'}
              action={
                <OverflowMenu
                  label={`Actions for ${w.url ?? 'this webhook'}`}
                  variant="invisible"
                  items={[
                    { label: 'Send test', onSelect: () => test.mutate({ webhookId: w.id }) },
                    {
                      label: 'Remove',
                      danger: true,
                      separator: true,
                      onSelect: () => setRemoving({ kind: 'webhook', item: w }),
                    },
                  ]}
                />
              }
            />
          ))}
          {watches.map((w) => (
            <ListRow
              key={`a-${w.id}`}
              interactive={false}
              title={w.channel_name || (w.target_kind === 'agent' ? 'My agent' : 'My channel')}
              note={w.channel_active === false ? 'Paused' : undefined}
              noteTone="warning"
              sub={[
                eventWords(w.events),
                w.channel_last_delivery_at
                  ? `Last: ${relativeAgo(w.channel_last_delivery_at)}`
                  : 'Nothing delivered yet',
              ]
                .filter(Boolean)
                .join(' · ')}
              action={
                <OverflowMenu
                  label={`Actions for ${w.channel_name ?? 'this watch'}`}
                  variant="invisible"
                  items={[
                    ...(w.channel_id
                      ? [
                          {
                            label: 'Send test',
                            onSelect: () => test.mutate({ channelId: w.channel_id! }),
                          },
                        ]
                      : []),
                    {
                      label: manager ? 'Remove' : 'Stop watching',
                      danger: true,
                      separator: true,
                      onSelect: () => setRemoving({ kind: 'watch', item: w }),
                    },
                  ]}
                />
              }
            />
          ))}
        </div>
      )}
      {!trashed && (
        <div className="tw:flex tw:flex-col tw:gap-3">
          <div>
            <Button variant="secondary" size="small" onClick={() => setWatching(true)}>
              {manager ? 'Send changes to my agent…' : 'Watch…'}
            </Button>
          </div>
          {manager && (
            <div className="tw:flex tw:flex-col tw:gap-2">
              <FormGroup>
                <Label htmlFor={urlId}>Send to a URL</Label>
                <TextInput
                  id={urlId}
                  placeholder="https://example.com/hooks/agnes"
                  autoComplete="off"
                  value={url}
                  onValueChange={setUrl}
                />
                <FormGroup.Help>A signed POST to a system of yours.</FormGroup.Help>
              </FormGroup>
              <div className="tw:flex tw:flex-col tw:gap-1" role="group" aria-label="When">
                {EVENTS.map((e) => (
                  <Checkbox
                    key={e.value}
                    checked={events.includes(e.value)}
                    onCheckedChange={(v) =>
                      setEvents((cur) =>
                        v === true ? [...cur, e.value] : cur.filter((x) => x !== e.value),
                      )
                    }
                  >
                    {e.label}
                  </Checkbox>
                ))}
              </div>
              {add.error && (
                <p className="tw:m-0 tw:text-sm tw:text-destructive" role="alert">
                  {add.error instanceof Error ? add.error.message : 'Could not add the webhook'}
                </p>
              )}
              <div className="tw:flex tw:gap-2">
                <Button
                  variant="secondary"
                  size="small"
                  disabled={!url.trim() || test.isPending}
                  onClick={() => test.mutate({ url: url.trim() })}
                >
                  Send test
                </Button>
                <Button
                  variant="secondary"
                  size="small"
                  disabled={!url.trim() || events.length === 0 || add.isPending}
                  onClick={() => add.mutate()}
                >
                  Add webhook
                </Button>
              </div>
            </div>
          )}
          <p className={HINT}>
            <AppLink href="/me/artifact-watches">All my watches</AppLink>
          </p>
        </div>
      )}
      {watching && (
        <WatchChannelDialog
          open
          quick
          onOpenChange={setWatching}
          client={api}
          artifact={{ id, title }}
          onWatched={() => {
            toast.success('Watching')
            void refresh()
          }}
        />
      )}
      <WebhookGuideDialog
        secret={secret}
        title="Webhook created"
        onOpenChange={(open) => !open && setSecret(null)}
      />
      {removing && (
        <ConfirmAction
          open
          title={
            removing.kind === 'webhook' ? 'Remove this webhook?' : 'Stop sending these changes?'
          }
          confirmLabel={removing.kind === 'webhook' ? 'Remove' : 'Stop'}
          busy={remove.isPending}
          tone="danger"
          onCancel={() => setRemoving(null)}
          onConfirm={() => remove.mutate(removing)}
        />
      )}
    </SidePanelSection>
  )
}

export function TransferSection({ api, id }: { api: ApiClient; id: string }) {
  const fieldId = useId()
  const [owner, setOwner] = useState('')
  const [confirming, setConfirming] = useState(false)
  const transfer = useMutation({
    mutationFn: () =>
      call(
        api.POST('/api/admin/artifacts/{artifact_id}/transfer-ownership', {
          params: { path: { artifact_id: id } },
          body: { new_owner_user_id: owner.trim() },
        } as never),
        'Could not transfer ownership',
      ),
    onSuccess: () => {
      toast.success('Ownership transferred')
      window.location.reload()
    },
  })
  return (
    <SidePanelSection
      title="Transfer ownership"
      description="Admin only. The new owner gets full control; you keep your current level."
    >
      <FormGroup>
        <Label htmlFor={fieldId}>New owner user ID</Label>
        <TextInput id={fieldId} placeholder="usr_…" value={owner} onValueChange={setOwner} />
      </FormGroup>
      <div>
        <Button
          variant="danger"
          size="small"
          disabled={!owner.trim()}
          onClick={() => setConfirming(true)}
        >
          Transfer
        </Button>
      </div>
      {confirming && (
        <ConfirmAction
          open
          title="Transfer ownership?"
          body="The new owner gets full control; you keep your current level."
          confirmLabel="Transfer"
          busy={transfer.isPending}
          tone="danger"
          error={transfer.error instanceof Error ? transfer.error.message : undefined}
          onCancel={() => setConfirming(false)}
          onConfirm={() => transfer.mutate()}
        />
      )}
    </SidePanelSection>
  )
}
