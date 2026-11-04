import { useQuery } from '@tanstack/react-query'
import { MetricTile, type MetricTileState } from '../../patterns/MetricTile'
import type { TileData, UsageCandidate, homeDashboardApi } from './api'
import { usageTileKey } from './livePins'
import { tileView } from './tileView'
import { usageSource } from './usageTiles'

type Client = ReturnType<typeof homeDashboardApi>

function stateOf(value: TileData | undefined, failed: boolean): MetricTileState {
  if (value) return tileView(value).state
  if (failed)
    return { kind: 'unavailable', title: 'Couldn’t load', message: 'Try again in a moment.' }
  return { kind: 'loading' }
}

export function UsageCard({
  client,
  candidate,
  pressed,
  busy,
  disabled,
  onToggle,
}: {
  client: Client
  candidate: UsageCandidate
  pressed: boolean
  busy: boolean
  disabled: boolean
  onToggle: () => void
}) {
  const data = useQuery({
    queryKey: usageTileKey(candidate.key),
    queryFn: () => client.usageData(candidate.key),
    staleTime: 60_000,
    retry: false,
  })
  return (
    <div className="metric-gallery__cell">
      <MetricTile
        label={candidate.label}
        state={stateOf(data.data, data.isError)}
        source={usageSource(candidate.scope)}
        updated={data.data?.refreshed_at}
        select={{ pressed, onToggle, busy, disabled: disabled && !pressed }}
      />
    </div>
  )
}
