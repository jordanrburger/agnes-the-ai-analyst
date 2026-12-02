import { ButtonInline } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { MetricTile, type MetricTileState } from '../../patterns/MetricTile'
import type { MetricCandidate, TileData, homeDashboardApi } from './api'
import { metricTileKey } from './livePins'
import { METRIC_SOURCE } from './metricTiles'
import { tileView } from './tileView'
import { useSeen } from './useSeen'

type Client = ReturnType<typeof homeDashboardApi>

const UNPINNABLE_TITLE = 'Can’t pin this number'

function stateOf(value: TileData | undefined, failed: boolean, retry: () => void): MetricTileState {
  if (value) {
    const state = tileView(value).state
    return state.kind === 'unavailable'
      ? { ...state, title: UNPINNABLE_TITLE, message: value.error ?? state.message }
      : state
  }
  if (failed)
    return {
      kind: 'unavailable',
      title: 'Couldn’t load',
      message: 'Try again in a moment.',
      action: (
        <ButtonInline color="link" onClick={retry}>
          Retry
        </ButtonInline>
      ),
    }
  return { kind: 'loading' }
}

const category = (raw: string) =>
  /^[a-z0-9]+(_[a-z0-9]+)*$/.test(raw)
    ? (raw.charAt(0).toUpperCase() + raw.slice(1)).replace(/_/g, ' ')
    : raw

export function MetricCard({
  client,
  candidate,
  pressed,
  busy,
  disabled,
  onToggle,
}: {
  client: Client
  candidate: MetricCandidate
  pressed: boolean
  busy: boolean
  disabled: boolean
  onToggle: () => void
}) {
  const { ref, seen } = useSeen<HTMLDivElement>()
  const data = useQuery({
    queryKey: metricTileKey(candidate.metric_id),
    queryFn: () => client.metricData(candidate.metric_id),
    enabled: seen,
    staleTime: 60_000,
    retry: false,
  })
  const state = stateOf(data.data, data.isError, () => void data.refetch())
  const broken = state.kind === 'unavailable'
  return (
    <div ref={ref} className="metric-gallery__cell">
      <MetricTile
        label={candidate.label}
        state={state}
        source={candidate.category ? category(candidate.category) : METRIC_SOURCE}
        updated={data.data?.refreshed_at}
        select={{ pressed, onToggle, busy, disabled: (disabled || broken) && !pressed }}
      />
    </div>
  )
}
