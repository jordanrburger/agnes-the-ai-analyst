import { useQueries, useQuery } from '@tanstack/react-query'
import { PINS_KEY, type HomePin, type TileCandidate, type homeDashboardApi } from './api'
import { APP_RETRY_MS, appTileKey } from './appTiles'

type Client = ReturnType<typeof homeDashboardApi>

export const candidateKey = (c: { artifact_id: string; query_name: string }) =>
  `${c.artifact_id}:${c.query_name}`

export const candidateTileQuery = (client: Client, candidate: TileCandidate, enabled = true) => ({
  queryKey: ['home-dashboard', 'tile', candidate.artifact_id, candidate.query_name],
  queryFn: () => client.tileData(candidate.artifact_id, candidate.query_name),
  enabled,
  staleTime: 60_000,
  retry: false,
})

export const storedCandidateQuery = (client: Client, candidate: TileCandidate) => ({
  queryKey: ['home-dashboard', 'tile-stored', candidate.artifact_id, candidate.query_name],
  queryFn: () => client.tileData(candidate.artifact_id, candidate.query_name, false),
  staleTime: 60_000,
  retry: false,
})

export const usageTileKey = (key: string) => ['home-dashboard', 'usage', key]

export const metricTileKey = (metricId: string) => ['home-dashboard', 'metric', metricId]

function pinQuery(client: Client, pin: HomePin) {
  if (pin.kind === 'usage')
    return {
      queryKey: usageTileKey(pin.query_name),
      queryFn: () => client.usageData(pin.query_name),
    }
  if (pin.kind === 'metric')
    return {
      queryKey: metricTileKey(pin.query_name),
      queryFn: () => client.metricData(pin.query_name),
    }
  if (pin.kind === 'app')
    return {
      queryKey: appTileKey(pin.artifact_id, pin.query_name),
      queryFn: () => client.appData(pin.artifact_id, pin.query_name),
      refetchInterval: (query: { state: { data?: { refusal?: { kind?: unknown } | null } } }) => {
        const kind = query.state.data?.refusal?.kind
        return kind === 'app_starting' ? APP_RETRY_MS : false
      },
    }
  return {
    queryKey: ['home-dashboard', 'tile', pin.artifact_id, pin.query_name],
    queryFn: () => client.tileData(pin.artifact_id, pin.query_name),
  }
}

export function tileQuery(client: Client, pin: HomePin) {
  return {
    ...pinQuery(client, pin),
    enabled: pin.available,
    initialData: pin.last_value ?? undefined,
    initialDataUpdatedAt: 0,
    staleTime: 60_000,
    retry: false,
  }
}

export function useLivePins(client: Client): {
  pins: HomePin[]
  listed: boolean
  settled: boolean
} {
  const list = useQuery({ queryKey: PINS_KEY, queryFn: client.pins, retryOnMount: false })
  const pins = list.data?.pins ?? []
  const tiles = useQueries({ queries: pins.map((pin) => tileQuery(client, pin)) })
  return {
    pins: pins.map((pin, i) => ({ ...pin, last_value: tiles[i]?.data ?? pin.last_value })),
    listed: !list.isPending,
    settled: !list.isPending && tiles.every((tile, i) => !pins[i]?.available || !tile.isPending),
  }
}
