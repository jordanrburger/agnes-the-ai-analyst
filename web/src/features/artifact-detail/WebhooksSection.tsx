import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink, ConfirmAction, Note, StateView } from '../../patterns'
import { toast } from '../../patterns/toast'
import { WatchChannelDialog, WebhookGuideDialog } from '../artifacts-filters/WatchChannelDialog'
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

export interface WebhooksSectionProps {
  client: ArtifactDetailApi
  apiClient: ApiClient
  artifact: { id: string; title: string }
  trashed: boolean
  finalEventsEnabled?: boolean
}

type Removing = { kind: 'webhook'; row: Webhook } | { kind: 'watch'; row: ArtifactWatch }

export function WebhooksSection({
  client,
  apiClient,
  artifact,
  trashed,
  finalEventsEnabled = false,
}: WebhooksSectionProps) {
  const queryClient = useQueryClient()
  const [guide, setGuide] = useState<{ secret: string; title: string } | null>(null)
  const [removing, setRemoving] = useState<Removing | null>(null)
  const [agentOpen, setAgentOpen] = useState(false)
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
            />
          ))}
          {mine.map((row) => (
            <WatchRow
              key={row.id}
              watch={row}
              removeLabel="Remove"
              onTest={client.testChannel}
              onRemove={() => setRemoving({ kind: 'watch', row })}
            />
          ))}
        </div>
      )}
      {!trashed && (
        <>
          <WebhookForm
            finalEventsEnabled={finalEventsEnabled}
            busy={create.isPending}
            error={create.error ? `Could not create the webhook: ${create.error.message}` : null}
            onTestUrl={(url, header) => client.testWebhookUrl(artifact.id, url, header)}
            onAdd={(body, reset) => create.mutate({ body, reset })}
          />
          <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
            <Button variant="secondary" size="small" onClick={() => setAgentOpen(true)}>
              Send to my agent
            </Button>
            <span className="tw:text-muted-foreground">
              Your agent reads what happened and tells you what it means.
            </span>
          </div>
        </>
      )}
      <p className="tw:m-0 tw:text-muted-foreground">
        To watch another artifact, use the eye on its row at{' '}
        <AppLink href="/artifacts">Artifacts</AppLink>.
      </p>
      <WatchChannelDialog
        open={agentOpen}
        onOpenChange={setAgentOpen}
        client={apiClient}
        artifact={artifact}
        canManage
        onWatched={() => {
          setAgentOpen(false)
          toast.success('Your agent now hears about this artifact')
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
            removing.kind === 'webhook' ? 'Remove this webhook?' : 'Stop sending to your agent?'
          }
          body={
            removing.kind === 'webhook'
              ? 'It stops receiving change notifications.'
              : 'Your agent setup stays; only this artifact stops using it.'
          }
          confirmLabel="Remove"
          busy={remove.isPending}
          error={remove.error?.message}
          onCancel={() => setRemoving(null)}
          onConfirm={() => remove.mutate(removing)}
        />
      )}
    </div>
  )
}
