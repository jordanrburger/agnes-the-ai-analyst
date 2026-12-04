import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { AppLink, Note, StateView } from '../../patterns'
import { toast } from '../../patterns/toast'
import { WatchChannelDialog } from '../artifacts-filters/WatchChannelDialog'
import { KEYS, type ArtifactDetailApi, type ArtifactWatch } from './api'
import { WatchRow } from './WatchRow'

export interface WatchSectionProps {
  client: ArtifactDetailApi
  apiClient: ApiClient
  artifact: { id: string; title: string }
  agentProfiles: boolean
  canManage?: boolean
  statusEvents?: boolean
}

export function WatchSection({
  client,
  apiClient,
  artifact,
  agentProfiles,
  canManage,
  statusEvents = true,
}: WatchSectionProps) {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const watches = useQuery({
    queryKey: KEYS.watches(artifact.id),
    queryFn: () => client.watches(artifact.id),
  })
  const refresh = () => void queryClient.invalidateQueries({ queryKey: KEYS.watches(artifact.id) })
  const stop = useMutation({
    mutationFn: (row: ArtifactWatch) => client.unwatch(artifact.id, row.id),
    onSuccess: () => {
      toast.success('Stopped watching')
      refresh()
    },
    onError: (error) => toast.error('Could not stop watching', { description: humanError(error) }),
  })
  const rows = watches.data ?? []
  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
      <p className="tw:m-0 tw:text-muted-foreground">
        Hear about new versions and comments — from your agent, which reads the change and tells you
        what it means, or at a URL of yours. Only you see this.{' '}
        <AppLink href="/me/artifact-watches">All my watches</AppLink>
      </p>
      {watches.isPending ? (
        <StateView state="loading" message="Loading your watches…" />
      ) : watches.error ? (
        <Note tone="danger">Could not load your watches: {humanError(watches.error)}</Note>
      ) : rows.length === 0 ? (
        <p className="tw:m-0 tw:text-muted-foreground">You are not watching this artifact yet.</p>
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-2">
          {rows.map((row) => (
            <WatchRow
              key={row.id}
              watch={row}
              removeLabel="Stop watching"
              onRemove={() => stop.mutate(row)}
              statusEvents={statusEvents}
            />
          ))}
        </div>
      )}
      <div>
        <Button variant="secondary" size="small" onClick={() => setOpen(true)}>
          Watch this artifact
        </Button>
      </div>
      <WatchChannelDialog
        open={open}
        onOpenChange={setOpen}
        client={apiClient}
        artifact={artifact}
        agentProfiles={agentProfiles}
        canManage={canManage}
        statusEvents={statusEvents}
        onWatched={() => {
          setOpen(false)
          toast.success('You are watching this artifact')
          refresh()
        }}
      />
    </div>
  )
}
