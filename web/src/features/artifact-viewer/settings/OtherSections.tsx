import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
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
import { SettingGroup, SettingRow } from '../../../patterns/SettingRow'
import { OwnerPicker, type OwnerChoice } from '../../owner-picker/OwnerPicker'
import { toast } from '../../../patterns/toast'
import { WebhookGuideDialog } from '../../artifacts-filters/WatchChannelDialog'
import { agentLabel, digestLabel, surfaceLabel } from '../../artifacts-filters/watchChannelApi'
import { artifactDetailApi } from '../../artifact-detail/api'
import { WebhookForm } from '../../artifact-detail/WebhookForm'
import { SwitchRow, useArtifactSave } from './autosave'
import { humanError } from '../../../api/errorMessages'
import { pluralize } from '../../../patterns/pluralize'

type Reads = components['schemas']['ArtifactReadsResponse']
type Webhook = components['schemas']['ArtifactWebhook']
type Watch = components['schemas']['ArtifactWatch']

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
  const save = useArtifactSave(api, id)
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
  const s = reads.data?.summary
  const readers = reads.data?.readers ?? []
  return (
    <SidePanelSection title="Activity">
      <SettingGroup>
        <SwitchRow
          label="Record who opens it"
          description="Who opened it and which version, at most once per reader every 15 minutes. Visitors of a public link are counted without a name."
          checked={enabled}
          save={(readership_enabled) => save({ readership_enabled })}
        />
      </SettingGroup>
      {!enabled && (s?.total ?? 0) === 0 ? null : reads.isPending ? (
        <StateView state="loading" message="Loading who opened it…" />
      ) : reads.isError ? (
        <StateView
          state="failed"
          message="Could not load who opened it."
          action={
            <Button variant="secondary" size="small" onClick={() => void reads.refetch()}>
              Try again
            </Button>
          }
        />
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
            <StateView
              state="empty"
              message={
                enabled
                  ? 'Nobody has opened this artifact since recording was turned on.'
                  : 'Recording is off. Turn it on to see who opens this artifact.'
              }
            />
          ) : (
            <>
              {!enabled && (
                <StateView
                  state="empty"
                  message="Recording is off. These numbers stop growing until you turn it back on."
                />
              )}
              {readers.map((r, i) => (
                <ListRow
                  key={r.user_id ?? `anon-${i}`}
                  interactive={false}
                  title={r.anonymous ? 'Public link, no sign-in' : r.name || r.email || 'Someone'}
                  sub={[
                    !r.anonymous && r.name && r.email ? r.email : null,
                    r.version_number ? `v${r.version_number}` : null,
                    pluralize(r.opens, 'open'),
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

const EVENT_WORD: Record<string, string> = {
  version: 'New version',
  comment: 'Comment',
  read: 'Read',
  expiry: 'Expiry',
}

const eventWords = (events: string[] | null | undefined) =>
  (events ?? []).map((e) => EVENT_WORD[e] ?? e).join(', ')

export function watchTarget(w: Watch): string | null {
  if (w.target_kind !== 'agent') return null
  const where = surfaceLabel(w.deliver_to)
  return `${agentLabel(w)}${where ? ` → ${where}` : ''}, ${digestLabel(w.digest_minutes)}`
}

export function NotificationsSection({
  api,
  id,
  manager,
  trashed,
}: {
  api: ApiClient
  id: string
  title: string
  manager: boolean
  trashed: boolean
}) {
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
  const client = artifactDetailApi(api)
  const [guide, setGuide] = useState<{ secret: string; title: string } | null>(null)
  const [removing, setRemoving] = useState<
    { kind: 'webhook'; item: Webhook } | { kind: 'watch'; item: Watch } | null
  >(null)
  const test = useMutation({
    mutationFn: async (target: { webhookId?: string; channelId?: string }) => {
      const run = target.webhookId
        ? api.POST('/api/artifacts/{artifact_id}/webhooks/{webhook_id}/test', {
            params: { path: { ...path, webhook_id: target.webhookId } },
            body: {},
          } as never)
        : api.POST('/api/me/artifact-watch-channels/{channel_id}/test', {
            params: { path: { channel_id: target.channelId } },
            body: {},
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
    onError: (e) => toast.error(humanError(e)),
  })
  const [adding, setAdding] = useState(false)
  const add = useMutation({
    mutationFn: (change: { body: Parameters<typeof client.createWebhook>[1]; reset: () => void }) =>
      client.createWebhook(id, change.body),
    meta: { errorShownInline: true, success: { inPlace: true } },
    onSuccess: (w, change) => {
      change.reset()
      setAdding(false)
      setGuide({ secret: w.secret ?? '', title: 'Webhook created' })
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
    onError: (e) => toast.error(humanError(e)),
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
        <StateView
          state="failed"
          message="Could not load notifications."
          action={
            <Button variant="secondary" size="small" onClick={() => void lists.refetch()}>
              Try again
            </Button>
          }
        />
      ) : webhooks.length + watches.length === 0 ? (
        <StateView
          state="empty"
          message={
            manager
              ? 'Nothing yet. Send changes to a URL below, or use Watch in the ⋯ menu.'
              : 'You are not watching this artifact yet. Use Watch in the ⋯ menu.'
          }
        />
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
                      label: 'How to verify',
                      onSelect: () => setGuide({ secret: '', title: 'How to verify a delivery' }),
                    },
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
                watchTarget(w),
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
      {!trashed && manager && !adding && (
        <div>
          <Button variant="secondary" size="small" onClick={() => setAdding(true)}>
            Add webhook
          </Button>
        </div>
      )}
      {!trashed && manager && adding && (
        <SettingGroup title="Send to a URL">
          <WebhookForm
            busy={add.isPending}
            error={add.error instanceof Error ? humanError(add.error) : null}
            onTestUrl={(url, header) => client.testWebhookUrl(id, url, header)}
            onAdd={(body, reset) => add.mutate({ body, reset })}
          />
          <div>
            <Button variant="invisible" size="small" onClick={() => setAdding(false)}>
              Cancel
            </Button>
          </div>
        </SettingGroup>
      )}
      {!trashed && (
        <AppLink href="/me/artifact-watches" className="tw:text-sm">
          All my watches
        </AppLink>
      )}
      <WebhookGuideDialog
        secret={guide?.secret ?? null}
        title={guide?.title ?? ''}
        onOpenChange={(open) => !open && setGuide(null)}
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
  const [owner, setOwner] = useState<OwnerChoice | null>(null)
  const [confirming, setConfirming] = useState(false)
  const transfer = useMutation({
    mutationFn: () =>
      call(
        api.POST('/api/admin/artifacts/{artifact_id}/transfer-ownership', {
          params: { path: { artifact_id: id } },
          body: { new_owner_user_id: owner?.id ?? '' },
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
      <SettingGroup>
        <SettingRow
          layout="stacked"
          label="New owner"
          description="Search by name or email."
          control={({ controlId }) => (
            <OwnerPicker api={api} id={controlId} value={owner} onChange={setOwner} />
          )}
        />
        <SettingRow
          label="Transfer this artifact"
          description={owner ? `${owner.label} becomes the owner.` : 'Pick the new owner first.'}
          control={() => (
            <Button
              variant="danger"
              size="small"
              disabledReason={owner ? undefined : 'Pick the new owner first.'}
              onClick={() => setConfirming(true)}
            >
              Transfer
            </Button>
          )}
        />
      </SettingGroup>
      {confirming && (
        <ConfirmAction
          open
          title="Transfer ownership?"
          body={`${owner?.label ?? 'The new owner'} gets full control; you keep your current level.`}
          confirmLabel="Transfer"
          busy={transfer.isPending}
          tone="danger"
          error={transfer.error instanceof Error ? humanError(transfer.error) : undefined}
          onCancel={() => setConfirming(false)}
          onConfirm={() => transfer.mutate()}
        />
      )}
    </SidePanelSection>
  )
}
