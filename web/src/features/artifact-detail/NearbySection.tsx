import { Button } from '@keboola/design'
import { useMutation, useQueries, useQueryClient, type UseQueryResult } from '@tanstack/react-query'
import { Note } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { toast } from '../../patterns/toast'
import { NearbyResults } from '../nearby/NearbyResults'
import {
  emptyReason,
  placeOf,
  statusReason,
  type NearbyResponse,
  type NearbyResult,
} from '../nearby/nearby'
import { KEYS, type ArtifactDetailApi } from './api'

export interface NearbySectionProps {
  client: ArtifactDetailApi
  artifactId: string
  query: UseQueryResult<NearbyResponse>
  active: boolean
  canEdit: boolean
  pageLinks: boolean
}

const READER_URL_STALE = 5 * 60_000

export function NearbySection({
  client,
  artifactId,
  query,
  active,
  canEdit,
  pageLinks,
}: NearbySectionProps) {
  const queryClient = useQueryClient()
  const items: NearbyResult[] = query.data?.index.status === 'ok' ? query.data.data : []
  const urls = useQueries({
    queries: items.map((item) => ({
      queryKey: KEYS.readerUrl(item.artifact_id),
      queryFn: () => client.readerUrl(item.artifact_id),
      staleTime: READER_URL_STALE,
      enabled: active,
    })),
  })
  const readerUrls = new Map(items.map((item, at) => [item.artifact_id, urls[at]?.data]))
  const add = useMutation({
    mutationFn: (target: string) => client.addRelated(artifactId, target),
    onSuccess: () => {
      toast.success('Added to related')
      void queryClient.invalidateQueries({ queryKey: KEYS.nearby(artifactId) })
      void queryClient.invalidateQueries({ queryKey: KEYS.graph(artifactId) })
      void queryClient.invalidateQueries({ queryKey: KEYS.links(artifactId) })
    },
  })

  if (query.isError) {
    return (
      <StateView
        state="failed"
        message="Nearby artifacts did not load."
        action={
          <Button variant="secondary" size="small" onClick={() => void query.refetch()}>
            Try again
          </Button>
        }
      />
    )
  }
  if (!query.data) return <StateView state="loading" message="Loading nearby artifacts" />
  const { index } = query.data
  if (index.status !== 'ok') return <Note tone="neutral">{statusReason(index)}</Note>
  if (items.length === 0) return <StateView state="empty" message={emptyReason(index)} />

  return (
    <NearbyResults
      label="Nearby artifacts"
      items={items}
      partial={index.partial}
      placeOf={(item, pair) =>
        placeOf(item.artifact_id, pair, item.page_id, readerUrls.get(item.artifact_id), pageLinks)
      }
      add={
        canEdit
          ? {
              onAdd: (item) => add.mutate(item.artifact_id),
              adding: add.isPending ? (add.variables ?? null) : null,
              busy: add.isPending,
            }
          : undefined
      }
    />
  )
}
