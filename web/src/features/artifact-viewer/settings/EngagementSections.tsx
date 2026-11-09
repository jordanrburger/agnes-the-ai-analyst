import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import type { ApiClient } from '../../../api/client'
import { humanError } from '../../../api/errorMessages'
import {
  ConfirmAction,
  ListRow,
  OverflowMenu,
  SidePanelSection,
  StateView,
  relativeAgo,
} from '../../../patterns'
import { pluralize } from '../../../patterns/pluralize'
import { SettingGroup, SettingRow } from '../../../patterns/SettingRow'
import { toast } from '../../../patterns/toast'
import {
  artifactDetailApi,
  KEYS,
  type ArtifactWatch,
  type DeliveryTestResult,
  type Webhook,
} from '../../artifact-detail/api'
import { UtmLinkDialog } from '../../artifact-detail/UtmLinkDialog'
import { activeTimeText, scrollText, visitLabel } from '../../artifact-detail/visits'
import { WebhookForm } from '../../artifact-detail/WebhookForm'
import { WatchChannelDialog, WebhookGuideDialog } from '../../artifacts-filters/WatchChannelDialog'
import { eventWords, watchTarget } from './OtherSections'
import { SwitchRow, useArtifactSave } from './autosave'

export function readsSummary(
  s: { total: number; unique_readers: number; anonymous: number; last_read_at?: string | null },
  recording: boolean,
): string {
  if (s.total === 0)
    return recording
      ? 'Nobody has opened it since recording was turned on.'
      : 'Recording is off. Turn it on to see who opens it.'
  const parts = [
    `${pluralize(s.total, 'open')} by ${pluralize(s.unique_readers, 'reader')}`,
    s.anonymous ? `${s.anonymous} through the public link` : null,
    s.last_read_at ? `last ${relativeAgo(String(s.last_read_at))}` : null,
  ].filter(Boolean)
  return `${parts.join(', ')}.${recording ? '' : ' Recording is off, so these numbers stop growing.'}`
}

const VISITS_SHOWN = 10

export function AnalyticsRows({
  api,
  id,
  recording,
  publicUrl,
}: {
  api: ApiClient
  id: string
  recording: boolean
  publicUrl: string | null
}) {
  const client = artifactDetailApi(api)
  const save = useArtifactSave(api, id)
  const [utmOpen, setUtmOpen] = useState(false)
  const reads = useQuery({ queryKey: KEYS.reads(id), queryFn: () => client.reads(id) })
  const visits = useQuery({ queryKey: KEYS.visits(id), queryFn: () => client.visits(id) })
  const summary = reads.data?.summary
  const readers = reads.data?.readers ?? []
  const shownVisits = (visits.data?.visits ?? []).slice(0, VISITS_SHOWN)
  const visitsTotal = visits.data?.total ?? 0
  return (
    <SidePanelSection
      title="Analytics"
      description="Who opens it and how they read it. Only people who manage it see this."
    >
      <SettingGroup>
        <SwitchRow
          label="Record who opens it"
          description="Who opened it and which version, at most once per reader every 15 minutes. Visitors of a public link are counted without a name."
          checked={recording}
          save={(readership_enabled) => save({ readership_enabled })}
        />
      </SettingGroup>
      {reads.isPending ? (
        <StateView state="loading" message="Loading who opened it…" />
      ) : reads.isError || !summary ? (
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
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            {readsSummary(summary, recording)}
          </p>
          {readers.length > 0 && (
            <SettingGroup title="Readers">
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
            </SettingGroup>
          )}
        </>
      )}
      {(recording || shownVisits.length > 0) &&
        (visits.isError ? (
          <StateView
            state="failed"
            message="Could not load visits."
            action={
              <Button variant="secondary" size="small" onClick={() => void visits.refetch()}>
                Try again
              </Button>
            }
          />
        ) : shownVisits.length > 0 ? (
          <SettingGroup title="Visits">
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              {visitsTotal > shownVisits.length
                ? `The latest ${shownVisits.length} of ${visitsTotal}. `
                : ''}
              Time and scroll are an estimate from the reader&apos;s browser.
            </p>
            {shownVisits.map((v) => (
              <ListRow
                key={v.id}
                interactive={false}
                title={v.reader.name}
                sub={[
                  relativeAgo(v.started_at),
                  v.page_title ?? null,
                  visitLabel(v.utm) || null,
                  activeTimeText(v.active_seconds),
                  scrollText(v),
                ]
                  .filter(Boolean)
                  .join(' · ')}
              />
            ))}
          </SettingGroup>
        ) : null)}
      {publicUrl ? (
        <div>
          <Button variant="secondary" size="small" onClick={() => setUtmOpen(true)}>
            Create UTM link
          </Button>
          <UtmLinkDialog open={utmOpen} publicUrl={publicUrl} onClose={() => setUtmOpen(false)} />
        </div>
      ) : (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          UTM links need a public link. Turn one on in Share.
        </p>
      )}
    </SidePanelSection>
  )
}

function testText(r: DeliveryTestResult): { text: string; ok: boolean } {
  if (r.ok === false)
    return { text: `Test failed: ${r.error ?? `HTTP ${r.status_code ?? '?'}`}`, ok: false }
  return {
    text: `Test delivered${r.status_code ? `, HTTP ${r.status_code}` : ''}${r.duration_ms ? ` in ${r.duration_ms} ms` : ''}`,
    ok: true,
  }
}

type Removing = { kind: 'webhook'; row: Webhook } | { kind: 'watch'; row: ArtifactWatch }

export function WebhookRows({
  api,
  id,
  title,
  trashed,
  agentProfiles,
  finalEvents,
}: {
  api: ApiClient
  id: string
  title: string
  trashed: boolean
  agentProfiles: boolean
  finalEvents: boolean
}) {
  const client = artifactDetailApi(api)
  const queryClient = useQueryClient()
  const webhooks = useQuery({ queryKey: KEYS.webhooks(id), queryFn: () => client.webhooks(id) })
  const watches = useQuery({ queryKey: KEYS.watches(id), queryFn: () => client.watches(id) })
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: KEYS.webhooks(id) })
    void queryClient.invalidateQueries({ queryKey: KEYS.watches(id) })
  }
  const [adding, setAdding] = useState(false)
  const [channelOpen, setChannelOpen] = useState(false)
  const [guide, setGuide] = useState<{ secret: string; title: string } | null>(null)
  const [removing, setRemoving] = useState<Removing | null>(null)
  const test = useMutation({
    mutationFn: (target: { webhookId?: string; channelId?: string }) =>
      target.webhookId
        ? client.testWebhook(id, target.webhookId)
        : client.testChannel(target.channelId ?? ''),
    onSuccess: (r) => {
      const line = testText(r)
      if (line.ok) toast.success(line.text)
      else toast.error(line.text)
    },
    onError: (e) => toast.error(humanError(e)),
  })
  const create = useMutation({
    mutationFn: (change: { body: Parameters<typeof client.createWebhook>[1]; reset: () => void }) =>
      client.createWebhook(id, change.body),
    meta: { errorShownInline: true, success: { inPlace: true } },
    onSuccess: (w, change) => {
      change.reset()
      setAdding(false)
      setGuide({ secret: w.secret ?? '', title: 'Webhook created' })
      refresh()
    },
  })
  const remove = useMutation({
    mutationFn: (target: Removing) =>
      target.kind === 'webhook'
        ? client.deleteWebhook(id, target.row.id)
        : client.unwatch(id, target.row.id),
    onSuccess: (_r, target) => {
      toast.success(target.kind === 'webhook' ? 'Webhook removed' : 'Stopped sending')
      setRemoving(null)
      refresh()
    },
  })
  const hooks = webhooks.data ?? []
  const mine = watches.data ?? []
  const failed = webhooks.isError || watches.isError
  return (
    <SidePanelSection
      title="Webhooks"
      description="Tell a system or your own agent when something happens to it. Only people who manage it see these."
    >
      {webhooks.isPending || watches.isPending ? (
        <StateView state="loading" message="Loading webhooks…" />
      ) : failed ? (
        <StateView
          state="failed"
          message="Could not load webhooks."
          action={
            <Button variant="secondary" size="small" onClick={refresh}>
              Try again
            </Button>
          }
        />
      ) : hooks.length + mine.length === 0 ? (
        <StateView
          state="empty"
          message="Nothing yet. Add a webhook, or send changes to a channel you already saved."
        />
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-1">
          {hooks.map((w) => (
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
                      onSelect: () => setRemoving({ kind: 'webhook', row: w }),
                    },
                  ]}
                />
              }
            />
          ))}
          {mine.map((w) => (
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
                  label={`Actions for ${w.channel_name ?? 'this channel'}`}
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
                      label: 'Remove',
                      danger: true,
                      separator: true,
                      onSelect: () => setRemoving({ kind: 'watch', row: w }),
                    },
                  ]}
                />
              }
            />
          ))}
        </div>
      )}
      {!trashed && !adding && (
        <div className="tw:flex tw:flex-wrap tw:gap-2">
          <Button variant="secondary" size="small" onClick={() => setAdding(true)}>
            Add webhook
          </Button>
          <Button variant="invisible" size="small" onClick={() => setChannelOpen(true)}>
            Use a saved channel
          </Button>
        </div>
      )}
      {!trashed && adding && (
        <SettingGroup title="New webhook">
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            Nothing is sent until you add it.
          </p>
          <WebhookForm
            finalEventsEnabled={finalEvents}
            busy={create.isPending}
            error={create.error ? humanError(create.error) : null}
            onTestUrl={(url, header) => client.testWebhookUrl(id, url, header)}
            onAdd={(body, reset) => create.mutate({ body, reset })}
          />
          <div>
            <Button variant="invisible" size="small" onClick={() => setAdding(false)}>
              Cancel
            </Button>
          </div>
        </SettingGroup>
      )}
      <WatchChannelDialog
        open={channelOpen}
        onOpenChange={setChannelOpen}
        client={api}
        artifact={{ id, title }}
        agentProfiles={agentProfiles}
        canManage
        onWatched={() => {
          toast.success('Changes now go to that channel')
          refresh()
        }}
      />
      <WebhookGuideDialog
        secret={guide?.secret ?? null}
        title={guide?.title ?? ''}
        onOpenChange={(open) => !open && setGuide(null)}
      />
      {removing && (
        <ConfirmAction
          open
          tone="danger"
          title={
            removing.kind === 'webhook' ? 'Remove this webhook?' : 'Stop sending to this channel?'
          }
          body={
            removing.kind === 'webhook'
              ? 'It stops receiving change notifications.'
              : 'The channel stays in My watches; only this artifact stops using it.'
          }
          confirmLabel="Remove"
          busy={remove.isPending}
          error={remove.error ? humanError(remove.error) : undefined}
          onCancel={() => setRemoving(null)}
          onConfirm={() => remove.mutate(removing)}
        />
      )}
    </SidePanelSection>
  )
}

export interface OwnershipActions {
  rename: () => void
  rotate: () => void
  setPassword: () => void
  clearPassword: () => void
  trash: () => void
  restore: () => void
  purge: () => void
}

export function OwnershipRows({
  actions,
  hasPassword,
  isPublic,
  trashed,
  owner,
  transfer,
}: {
  actions: OwnershipActions
  hasPassword: boolean
  isPublic: boolean
  trashed: boolean
  owner: boolean
  transfer?: ReactNode
}) {
  const button =
    (label: string, onClick: () => void, quiet = false) =>
    () => (
      <Button variant={quiet ? 'invisible' : 'secondary'} size="small" onClick={onClick}>
        {label}
      </Button>
    )
  return (
    <SidePanelSection title="Ownership">
      {!trashed && (
        <SettingGroup>
          <SettingRow
            label="Name"
            description="The title readers see in the list and at the top of the page."
            control={button('Rename…', actions.rename)}
          />
          {owner && (
            <SettingRow
              label="Link"
              description="A new link stops the old one from working. People who still have access open it from Agnes."
              control={button('Get a new link…', actions.rotate)}
            />
          )}
          {owner && (hasPassword || isPublic) && (
            <SettingRow
              label="Password"
              description={
                hasPassword
                  ? 'Readers of the link need the password. Signed-in people with access don’t.'
                  : 'Ask for a password before the link opens.'
              }
              control={() => (
                <span className="tw:flex tw:gap-2">
                  {isPublic && (
                    <Button variant="secondary" size="small" onClick={actions.setPassword}>
                      {hasPassword ? 'Change…' : 'Set password…'}
                    </Button>
                  )}
                  {hasPassword && (
                    <Button variant="invisible" size="small" onClick={actions.clearPassword}>
                      Clear
                    </Button>
                  )}
                </span>
              )}
            />
          )}
        </SettingGroup>
      )}
      {transfer}
      <SettingGroup>
        {trashed ? (
          <SettingRow
            label="In the trash"
            description="Readers can’t open it until it’s restored."
            control={() => (
              <span className="tw:flex tw:gap-2">
                <Button variant="secondary" size="small" onClick={actions.restore}>
                  Restore
                </Button>
                {owner && (
                  <Button variant="invisible" size="small" onClick={actions.purge}>
                    Delete forever…
                  </Button>
                )}
              </span>
            )}
          />
        ) : (
          <SettingRow
            label="Trash"
            description="Readers lose access until it’s restored. You can restore it from the trash."
            control={button('Move to trash…', actions.trash, true)}
          />
        )}
      </SettingGroup>
    </SidePanelSection>
  )
}
