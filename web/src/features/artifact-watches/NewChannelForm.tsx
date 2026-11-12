import { Alert, Button } from '@keboola/design'
import { useState } from 'react'
import { toast } from '../../patterns/toast'
import { ChannelFields } from '../artifacts-filters/ChannelFields'
import { useChannelDraft } from '../artifacts-filters/useChannelDraft'
import { WebhookGuideDialog } from '../artifacts-filters/WatchChannelDialog'
import type {
  WatchChannel,
  WatchChannelsResponse,
  watchChannelApi,
  WatcherAgent,
} from '../artifacts-filters/watchChannelApi'

export interface NewChannelFormProps {
  api: ReturnType<typeof watchChannelApi>
  channels: WatchChannel[]
  surfaces: WatchChannelsResponse['surface_status'] | undefined
  agents: WatcherAgent[] | undefined
  agentsFailed: boolean
  refreshAgents: () => Promise<WatcherAgent[]>
  onCreated: () => void
}

export function NewChannelForm({ onCreated, ...options }: NewChannelFormProps) {
  const draft = useChannelDraft(options)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [secret, setSecret] = useState<string | null>(null)

  const submit = async () => {
    setError(null)
    setBusy(true)
    try {
      const made = await draft.create()
      if (made.secret) setSecret(made.secret)
      toast.success('Channel created')
      onCreated()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <ChannelFields draft={draft} />
      {error && <Alert variant="error">{error}</Alert>}
      <div>
        <Button type="button" variant="primary" disabled={busy} onClick={() => void submit()}>
          Create channel
        </Button>
      </div>
      <WebhookGuideDialog
        secret={secret}
        title="Channel created"
        onOpenChange={(open) => !open && setSecret(null)}
      />
    </div>
  )
}
