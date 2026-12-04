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
import { failureText } from '../../artifact-detail/webhooks'
import { deliveryLine, testResultLine, type Line } from '../../artifact-watches/text'
import { WatchChannelDialog, WebhookGuideDialog } from '../../artifacts-filters/WatchChannelDialog'
import { eventWords, watchTarget } from './OtherSections'
import { SwitchRow, useArtifactSave } from './autosave'
import { useBrand } from '../../../brand'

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
  onShare,
}: {
  api: ApiClient
  id: string
  recording: boolean
  publicUrl: string | null
  onShare?: () => void
}) {
  const client = artifactDetailApi(api)
  const queryClient = useQueryClient()
  const saveSetting = useArtifactSave(api, id, 'Analytics settings saved.')
  const save = async (body: Record<string, unknown>) => {
    await saveSetting(body)
    void queryClient.invalidateQueries({ queryKey: KEYS.reads(id) })
  }
  const [utmOpen, setUtmOpen] = useState(false)
  const [allVisits, setAllVisits] = useState(false)
  const reads = useQuery({ queryKey: KEYS.reads(id), queryFn: () => client.reads(id) })
  const visits = useQuery({ queryKey: KEYS.visits(id), queryFn: () => client.visits(id) })
  const summary = reads.data?.summary
  const readers = reads.data?.readers ?? []
  const fetchedVisits = visits.data?.visits ?? []
  const shownVisits = allVisits ? fetchedVisits : fetchedVisits.slice(0, VISITS_SHOWN)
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
        ) : recording && visits.data ? (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            No visits measured yet. A visit appears after someone opens it and reads the page.
          </p>
        ) : null)}
      {fetchedVisits.length > shownVisits.length && (
        <div>
          <Button variant="invisible" size="small" onClick={() => setAllVisits(true)}>
            Show all {fetchedVisits.length}
          </Button>
        </div>
      )}
      {publicUrl ? (
        <div>
          <Button variant="secondary" size="small" onClick={() => setUtmOpen(true)}>
            Create tracked link
          </Button>
          <UtmLinkDialog open={utmOpen} publicUrl={publicUrl} onClose={() => setUtmOpen(false)} />
        </div>
      ) : (
        <p className="tw:m-0 tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-sm tw:text-muted-foreground">
          Tracked links need a public link.
          {onShare && (
            <Button variant="invisible" size="small" onClick={onShare}>
              Open Share
            </Button>
          )}
        </p>
      )}
    </SidePanelSection>
  )
}

type Removing = { kind: 'webhook'; row: Webhook } | { kind: 'watch'; row: ArtifactWatch }

function removeCopy(removing: Removing): { title: string; body: string } {
  if (removing.kind === 'webhook')
    return { title: 'Remove this webhook?', body: 'It stops receiving change notifications.' }
  if (removing.row.target_kind === 'url')
    return {
      title: 'Stop sending to this URL?',
      body: 'The channel stays in My watches; only this artifact stops using it.',
    }
  return {
    title: 'Stop sending to your agent?',
    body: 'Your agent setup stays; only this artifact stops using it.',
  }
}

function channelSub(w: ArtifactWatch, title: string): string | null {
  if (w.target_kind !== 'agent') return 'URL'
  const target = watchTarget(w)
  return target && target.startsWith(`${title} → `) ? target.slice(title.length + 3) : target
}

export function WebhookRows({
  api,
  id,
  title,
  trashed,
  agentProfiles,
  finalEvents,
  statusEvents = true,
}: {
  api: ApiClient
  id: string
  title: string
  trashed: boolean
  agentProfiles: boolean
  finalEvents: boolean
  statusEvents?: boolean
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
  const [results, setResults] = useState<Record<string, Line | 'sending'>>({})
  const runTest = async (key: string, send: () => Promise<DeliveryTestResult>) => {
    setResults((r) => ({ ...r, [key]: 'sending' }))
    try {
      const line = testResultLine(await send())
      setResults((r) => ({ ...r, [key]: line }))
      if (!line.failed) toast.success(line.text)
    } catch (error) {
      setResults((r) => ({
        ...r,
        [key]: { text: `Test failed: ${humanError(error)}`, failed: true },
      }))
    }
  }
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
  const testItem = (key: string, send: () => Promise<DeliveryTestResult>) =>
    results[key] === 'sending'
      ? {
          label: 'Sending a test…',
          onSelect: () => undefined,
          disabled: true,
          disabledReason: 'A test is on its way.',
        }
      : { label: 'Send test', onSelect: () => void runTest(key, send) }
  const failedNote = (key: string, fallback?: string) => {
    const r = results[key]
    if (r && r !== 'sending' && r.failed) return r.text
    return fallback
  }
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
        <SettingGroup>
          {hooks.map((w) => {
            const key = `w-${w.id}`
            const note = failedNote(
              key,
              w.active === false ? 'Disabled' : (failureText(w) ?? undefined),
            )
            return (
              <ListRow
                key={key}
                interactive={false}
                title={w.url ?? 'URL'}
                sub={[
                  'URL',
                  eventWords(w.events, statusEvents),
                  w.auth_header_name ? `Auth header: ${w.auth_header_name}` : null,
                ]
                  .filter(Boolean)
                  .join(' · ')}
                note={note}
                noteTone={w.active === false && note === 'Disabled' ? 'warning' : 'danger'}
                action={
                  <OverflowMenu
                    label={`Actions for ${w.url ?? 'this webhook'}`}
                    variant="invisible"
                    items={[
                      testItem(key, () => client.testWebhook(id, w.id)),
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
            )
          })}
          {mine.map((w) => {
            const key = `a-${w.id}`
            const name = w.channel_name || (w.target_kind === 'agent' ? 'My agent' : 'My channel')
            const delivery = deliveryLine({
              last_status: w.channel_last_status ?? w.last_status,
              last_error: w.channel_last_error ?? w.last_error,
              last_delivery_at: w.channel_last_delivery_at,
              last_event_at: w.last_event_at,
            })
            const note = failedNote(
              key,
              delivery.failed ? delivery.text : w.channel_active === false ? 'Paused' : undefined,
            )
            return (
              <ListRow
                key={key}
                interactive={false}
                title={name}
                note={note}
                noteTone={note === 'Paused' ? 'warning' : 'danger'}
                sub={[
                  channelSub(w, name),
                  eventWords(w.events, statusEvents),
                  delivery.failed ? null : delivery.text,
                ]
                  .filter(Boolean)
                  .join(' · ')}
                action={
                  <OverflowMenu
                    label={`Actions for ${name}`}
                    variant="invisible"
                    items={[
                      ...(w.channel_id
                        ? [testItem(key, () => client.testChannel(w.channel_id!))]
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
            )
          })}
        </SettingGroup>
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
            finalEventsEnabled={finalEvents && statusEvents}
            statusEventsEnabled={statusEvents}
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
        statusEvents={statusEvents}
        onWatched={(_channelId, _isDefault, _events, kind) => {
          toast.success(
            kind === 'url'
              ? 'Changes to this artifact now go to your URL'
              : 'Your agent now hears about this artifact',
          )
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
          {...removeCopy(removing)}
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

const actionButton =
  (label: string, onClick: () => void, quiet = false) =>
  () => (
    <Button variant={quiet ? 'invisible' : 'secondary'} size="small" onClick={onClick}>
      {label}
    </Button>
  )

export function NameRows({ title, onRename }: { title: string; onRename: () => void }) {
  return (
    <SidePanelSection title="Name">
      <SettingGroup>
        <SettingRow
          label={title.trim() || 'Untitled artifact'}
          description="Readers see it in lists and at the top of the page."
          control={actionButton('Rename…', onRename)}
        />
      </SettingGroup>
    </SidePanelSection>
  )
}

export function LinkRows({
  actions,
  hasPassword,
  isPublic,
}: {
  actions: OwnershipActions
  hasPassword: boolean
  isPublic: boolean
}) {
  const brand = useBrand()
  return (
    <SidePanelSection title="Link">
      <SettingGroup>
        <SettingRow
          label="New link"
          description={`The old link stops working. People with access still open it from ${brand.full}.`}
          control={actionButton('Reset link…', actions.rotate)}
        />
        {(hasPassword || isPublic) && (
          <SettingRow
            label="Password"
            description={
              hasPassword
                ? 'Readers of the public link enter it first. Signed-in people with access don’t.'
                : 'Ask for a password before the public link opens.'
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
                    Clear password
                  </Button>
                )}
              </span>
            )}
          />
        )}
      </SettingGroup>
    </SidePanelSection>
  )
}

export function OwnershipRows({
  actions,
  trashed,
  owner,
  transfer,
}: {
  actions: OwnershipActions
  trashed: boolean
  owner: boolean
  transfer?: ReactNode
}) {
  return (
    <SidePanelSection title="Ownership">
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
                    Purge permanently…
                  </Button>
                )}
              </span>
            )}
          />
        ) : (
          <SettingRow
            label="Trash"
            description="Readers lose access until it’s restored. You can restore it from the trash."
            control={actionButton('Move to trash…', actions.trash, true)}
          />
        )}
      </SettingGroup>
    </SidePanelSection>
  )
}
