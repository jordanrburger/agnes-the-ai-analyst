import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink, ConfirmAction, Note, StateView } from '../../patterns'
import { toast } from '../../patterns/toast'
import { WatchChannelDialog, WebhookGuideDialog } from '../artifacts-filters/WatchChannelDialog'
import type { ChannelKind } from '../artifacts-filters/watchChannelApi'
import {
  KEYS,
  type ArtifactDetailApi,
  type ArtifactWatch,
  type Webhook,
  type WebhookCreate,
} from './api'
import { WatchRow } from './WatchRow'
import { WebhookForm } from './WebhookForm'
import { WebhookRow } from './WebhookRow'
import { humanError } from '../../api/errorMessages'

export interface WebhooksSectionProps {
  client: ArtifactDetailApi
  apiClient: ApiClient
  artifact: { id: string; title: string }
  trashed: boolean
  agentProfiles: boolean
  finalEventsEnabled?: boolean
  statusEventsEnabled?: boolean
}

type Removing = { kind: 'webhook'; row: Webhook } | { kind: 'watch'; row: ArtifactWatch }

const WATCHED_TOAST: Record<ChannelKind, string> = {
  agent: 'Your agent now hears about this artifact',
  url: 'Changes to this artifact now go to your URL',
}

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

export function WebhooksSection({
  client,
  apiClient,
  artifact,
  trashed,
  agentProfiles,
  finalEventsEnabled = false,
  statusEventsEnabled = true,
}: WebhooksSectionProps) {
  const queryClient = useQueryClient()
  const [guide, setGuide] = useState<{ secret: string; title: string } | null>(null)
  const [removing, setRemoving] = useState<Removing | null>(null)
  const [channelOpen, setChannelOpen] = useState(false)
  const webhooks = useQuery({
    queryKey: KEYS.webhooks(artifact.id),
    queryFn: () => client.webhooks(artifact.id),
  })
  const watches = useQuery({
    queryKey: KEYS.watches(artifact.id),
    queryFn: () => client.watches(artifact.id),
  })
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: KEYS.webhooks(artifact.id) })
    void queryClient.invalidateQueries({ queryKey: KEYS.watches(artifact.id) })
  }
  const create = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: (change: { body: WebhookCreate; reset: () => void }) =>
      client.createWebhook(artifact.id, change.body),
    onSuccess: (webhook, change) => {
      change.reset()
      refresh()
      setGuide({ secret: webhook.secret ?? '', title: 'Webhook created' })
    },
  })
  const remove = useMutation({
    mutationFn: (target: Removing) =>
      target.kind === 'webhook'
        ? client.deleteWebhook(artifact.id, target.row.id)
        : client.unwatch(artifact.id, target.row.id),
    onSuccess: (_result, target) => {
      toast.success(target.kind === 'webhook' ? 'Webhook removed' : 'Removed')
      setRemoving(null)
      refresh()
    },
  })
  const loading = webhooks.isPending || watches.isPending
  const failed = webhooks.error || watches.error
  const hooks = webhooks.data ?? []
  const mine = watches.data ?? []
  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
      <p className="tw:m-0 tw:text-muted-foreground">
        Tell a system — or your own agent — when something happens to this artifact. Only you and
        the other managers see these.
      </p>
      {loading ? (
        <StateView state="loading" message="Loading webhooks…" />
      ) : failed ? (
        <Note tone="danger">Could not load webhooks: {failed.message}</Note>
      ) : hooks.length === 0 && mine.length === 0 ? (
        <p className="tw:m-0 tw:text-muted-foreground">
          Nothing yet — send changes to a URL or to your agent below.
        </p>
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-2">
          {hooks.map((hook) => (
            <WebhookRow
              key={hook.id}
              webhook={hook}
              onTest={() => client.testWebhook(artifact.id, hook.id)}
              onGuide={() => setGuide({ secret: '', title: 'How to verify a delivery' })}
              onRemove={() => setRemoving({ kind: 'webhook', row: hook })}
              statusEvents={statusEventsEnabled}
            />
          ))}
          {mine.map((row) => (
            <WatchRow
              key={row.id}
              watch={row}
              removeLabel="Remove"
              onTest={client.testChannel}
              onRemove={() => setRemoving({ kind: 'watch', row })}
              statusEvents={statusEventsEnabled}
            />
          ))}
        </div>
      )}
      {!trashed && (
        <>
          <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
            <Button variant="secondary" size="small" onClick={() => setChannelOpen(true)}>
              Use a saved watch channel
            </Button>
            <span className="tw:text-muted-foreground">
              Send changes to your agent or a URL you already saved, or set up a new one.
            </span>
          </div>
          <WebhookForm
            finalEventsEnabled={finalEventsEnabled && statusEventsEnabled}
            statusEventsEnabled={statusEventsEnabled}
            busy={create.isPending}
            error={
              create.error ? `Could not create the webhook: ${humanError(create.error)}` : null
            }
            onTestUrl={(url, header) => client.testWebhookUrl(artifact.id, url, header)}
            onAdd={(body, reset) => create.mutate({ body, reset })}
          />
        </>
      )}
      <p className="tw:m-0 tw:text-muted-foreground">
        To watch another artifact, use the eye on its row at{' '}
        <AppLink href="/artifacts">Artifacts</AppLink>.
      </p>
      <WatchChannelDialog
        open={channelOpen}
        onOpenChange={setChannelOpen}
        client={apiClient}
        artifact={artifact}
        agentProfiles={agentProfiles}
        canManage
        statusEvents={statusEventsEnabled}
        onWatched={(_channelId, _madeDefault, _events, kind) => {
          toast.success(WATCHED_TOAST[kind])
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
    </div>
  )
}
