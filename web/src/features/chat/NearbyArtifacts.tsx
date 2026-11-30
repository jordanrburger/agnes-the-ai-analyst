import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { Note } from '../../patterns/Note'
import { StateView } from '../../patterns/StateView'
import { NearbyResults } from '../nearby/NearbyResults'
import { artifactsApi } from './artifactsApi'
import { loadDockNearby } from './nearby'

export const NearbyArtifacts = ({
  api,
  artifactRef,
  onOff,
}: {
  api: ApiClient
  artifactRef: string
  onOff: () => void
}) => {
  const artifacts = useMemo(() => artifactsApi(api), [api])
  const query = useQuery({
    queryKey: ['artifact-dock-nearby', artifactRef],
    queryFn: () => loadDockNearby(artifacts, artifactRef),
    staleTime: 60_000,
    retry: false,
  })
  const off = query.data?.kind === 'off'
  useEffect(() => {
    if (off) onOff()
  }, [off, onOff])

  if (query.isPending) return <StateView state="loading" message="Finding nearby artifacts" />
  if (query.isError)
    return (
      <StateView
        state="failed"
        message="Nearby artifacts did not load. Try again in a moment."
        action={
          <Button variant="secondary" size="small" onClick={() => void query.refetch()}>
            Try again
          </Button>
        }
      />
    )
  const view = query.data
  if (view.kind === 'off') return null
  if (view.kind === 'notice') return <Note tone="neutral">{view.reason}</Note>
  if (view.kind === 'empty') return <StateView state="empty" message={view.reason} />
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Other artifacts you can open that cover a topic close to this whole artifact.
      </p>
      <NearbyResults
        label="Nearby artifacts"
        items={view.items}
        placeOf={view.placeOf}
        partial={view.partial}
      />
    </div>
  )
}
