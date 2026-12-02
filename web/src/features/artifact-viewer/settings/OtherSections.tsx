import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../../api/client'
import type { components } from '../../../api/schema'
import { STATUS_EVENTS } from '../../artifact-detail/settings'
import {
  AppLink,
  ConfirmAction,
  ListRow,
  Note,
  OverflowMenu,
  SidePanelSection,
  StateView,
  relativeAgo,
} from '../../../patterns'
import { SettingGroup, SettingRow } from '../../../patterns/SettingRow'
import { OwnerPicker, type OwnerChoice } from '../../owner-picker/OwnerPicker'
import { toast } from '../../../patterns/toast'
import { agentLabel, digestLabel, surfaceLabel } from '../../artifacts-filters/watchChannelApi'
import { WEBHOOK_EVENTS } from '../../artifact-detail/webhooks'
import { humanError } from '../../../api/errorMessages'
import {
  invalidateTransfer,
  ownershipTransferApi,
  personName,
  type OwnershipOffer,
} from '../../ownership-transfer/api'
import { transferError } from '../../ownership-transfer/errors'
import { OfferBanner } from '../../ownership-transfer/OfferBanner'
import { TransferDialog } from '../../ownership-transfer/TransferDialog'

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

const EVENT_TITLE: Record<string, string> = Object.fromEntries(
  WEBHOOK_EVENTS.map((e) => [e.value, e.title]),
)

export const eventWords = (events: readonly string[] | null | undefined, statusOn = true) =>
  (events ?? [])
    .filter((e) => statusOn || !STATUS_EVENTS.has(e))
    .map((e) => EVENT_TITLE[e] ?? e)
    .join(', ')

export function watchTarget(w: Watch): string | null {
  if (w.target_kind !== 'agent') return null
  const where = surfaceLabel(w.deliver_to)
  return `${agentLabel(w)}${where ? ` → ${where}` : ''}, ${digestLabel(w.digest_minutes)}`
}

export function NotificationsSection({
  api,
  id,
  trashed,
  statusEvents = true,
}: {
  api: ApiClient
  id: string
  trashed: boolean
  statusEvents?: boolean
}) {
  const queryClient = useQueryClient()
  const path = { artifact_id: id }
  const key = ['artifact-viewer', id, 'notifications']
  const lists = useQuery({
    queryKey: key,
    queryFn: async () =>
      (
        await call<{ data?: Watch[] }>(
          api.GET('/api/artifacts/{artifact_id}/watches', { params: { path } } as never),
          'Could not load watches',
        )
      ).data ?? [],
  })
  const refresh = () => queryClient.invalidateQueries({ queryKey: key })
  const [removing, setRemoving] = useState<Watch | null>(null)
  const test = useMutation({
    mutationFn: (channelId: string) =>
      call<{
        ok?: boolean
        status_code?: number | null
        elapsed_ms?: number | null
        error?: string | null
      }>(
        api.POST('/api/me/artifact-watch-channels/{channel_id}/test', {
          params: { path: { channel_id: channelId } },
          body: {},
        } as never),
        'Test failed',
      ),
    onSuccess: (r) =>
      r.ok === false
        ? toast.error(`Test failed: ${r.error ?? `HTTP ${r.status_code ?? '?'}`}`)
        : toast.success(
            `Test delivered${r.status_code ? `, HTTP ${r.status_code}` : ''}${r.elapsed_ms ? ` in ${r.elapsed_ms} ms` : ''}`,
          ),
    onError: (e) => toast.error(humanError(e)),
  })
  const remove = useMutation({
    mutationFn: (w: Watch) =>
      call(
        api.DELETE('/api/artifacts/{artifact_id}/watches/{watch_id}', {
          params: { path: { ...path, watch_id: w.id } },
        } as never),
        'Could not remove it',
      ),
    onSuccess: () => {
      toast.success('Stopped watching')
      setRemoving(null)
      void refresh()
    },
    onError: (e) => toast.error(humanError(e)),
  })
  const watches = lists.data ?? []
  return (
    <SidePanelSection
      title="Watching"
      description="Hear about new versions and comments. Only you see this."
    >
      {lists.isPending ? (
        <StateView state="loading" message="Loading…" />
      ) : lists.isError ? (
        <StateView
          state="failed"
          message="Could not load your watches."
          action={
            <Button variant="secondary" size="small" onClick={() => void lists.refetch()}>
              Try again
            </Button>
          }
        />
      ) : watches.length === 0 ? (
        <StateView
          state="empty"
          message="You are not watching this artifact yet. Use Watch in the title menu."
        />
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-1">
          {watches.map((w) => (
            <ListRow
              key={w.id}
              interactive={false}
              title={w.channel_name || (w.target_kind === 'agent' ? 'My agent' : 'My channel')}
              note={w.channel_active === false ? 'Paused' : undefined}
              noteTone="warning"
              sub={[
                watchTarget(w),
                eventWords(w.events, statusEvents),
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
                      ? [{ label: 'Send test', onSelect: () => test.mutate(w.channel_id!) }]
                      : []),
                    {
                      label: 'Stop watching',
                      danger: true,
                      separator: true,
                      onSelect: () => setRemoving(w),
                    },
                  ]}
                />
              }
            />
          ))}
        </div>
      )}
      {!trashed && (
        <AppLink href="/me/artifact-watches" className="tw:text-sm">
          All my watches
        </AppLink>
      )}
      {removing && (
        <ConfirmAction
          open
          title="Stop sending these changes?"
          confirmLabel="Stop"
          busy={remove.isPending}
          tone="danger"
          onCancel={() => setRemoving(null)}
          onConfirm={() => remove.mutate(removing)}
        />
      )}
    </SidePanelSection>
  )
}

const OFFER_DESCRIPTION =
  'Offering ownership hands it to the new owner when they accept, with its sharing and live data.'

export function OfferOwnership({
  api,
  id,
  me,
  ownerId,
  ownerName,
  offer,
  canOffer,
  brand,
}: {
  api: ApiClient
  id: string
  me: string | null
  ownerId: string | null | undefined
  ownerName: string
  offer: OwnershipOffer | null
  canOffer: boolean
  brand: string
}) {
  const queryClient = useQueryClient()
  const client = useMemo(() => ownershipTransferApi(api), [api])
  const [open, setOpen] = useState(false)
  const cancel = useMutation({
    mutationFn: (transferId: string) => client.cancel(transferId),
    meta: { errorShownInline: true },
    onSuccess: () => {
      toast.success('Offer cancelled')
      invalidateTransfer(queryClient, id)
    },
    onError: () => invalidateTransfer(queryClient, id),
  })
  const waiting = offer?.status === 'pending' ? offer : null
  if (waiting && me && waiting.to_user.id === me)
    return <OfferBanner api={api} artifactId={id} offer={waiting} look="page" />
  if (waiting && waiting.from_user.id !== me)
    return (
      <Note tone="warn" role="status">
        {`${personName(waiting.from_user)} offered ownership to ${personName(waiting.to_user)}`}
      </Note>
    )
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {waiting ? (
        <Note
          tone="warn"
          role="status"
          heading={`Waiting for ${personName(waiting.to_user)} to accept`}
          actions={[
            {
              label: cancel.isPending ? 'Cancelling…' : 'Cancel offer',
              onClick: () => {
                if (!cancel.isPending) cancel.mutate(waiting.id)
              },
            },
          ]}
        >
          {`Sent ${relativeAgo(waiting.created_at)}. Nothing changes until they do.`}
        </Note>
      ) : canOffer ? (
        <SettingGroup>
          <SettingRow
            label={ownerName}
            description={OFFER_DESCRIPTION}
            control={() => (
              <Button variant="secondary" size="small" onClick={() => setOpen(true)}>
                Offer ownership…
              </Button>
            )}
          />
        </SettingGroup>
      ) : null}
      {cancel.error && (
        <Note tone="danger" role="alert">
          {`Could not cancel the offer: ${transferError(cancel.error)}`}
        </Note>
      )}
      <TransferDialog
        api={api}
        artifactId={id}
        ownerId={ownerId}
        open={open}
        onClose={() => setOpen(false)}
        facts={{ brand }}
      />
    </div>
  )
}

export function TransferSection({
  api,
  id,
  dataMode = null,
  waitingFor = null,
}: {
  api: ApiClient
  id: string
  dataMode?: string | null
  waitingFor?: string | null
}) {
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
              variant="secondary"
              size="small"
              disabledReason={
                waitingFor
                  ? `Waiting for ${waitingFor} to accept the owner’s offer.`
                  : owner
                    ? undefined
                    : 'Pick the new owner first.'
              }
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
        >
          {dataMode !== 'none' && (
            <Note tone="warn">
              {dataMode === null
                ? 'This artifact may have live data. '
                : 'This artifact has live data. '}
              Moving it does not change whose data it reads or which version it runs. If that data
              runs under an inactive account, or its author is no longer an approved live-data
              author, it stays held until someone picks an active account or an approved author
              publishes a new version.
            </Note>
          )}
        </ConfirmAction>
      )}
    </SidePanelSection>
  )
}
