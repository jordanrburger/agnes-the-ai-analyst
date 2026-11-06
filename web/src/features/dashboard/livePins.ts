import { useQueries, useQuery } from '@tanstack/react-query'
import { PINS_KEY, type HomePin, type homeDashboardApi } from './api'

type Client = ReturnType<typeof homeDashboardApi>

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

export function useLivePins(client: Client): { pins: HomePin[]; settled: boolean } {
  const list = useQuery({ queryKey: PINS_KEY, queryFn: client.pins, retryOnMount: false })
  const pins = list.data?.pins ?? []
  const tiles = useQueries({ queries: pins.map((pin) => tileQuery(client, pin)) })
  return {
    pins: pins.map((pin, i) => ({ ...pin, last_value: tiles[i]?.data ?? pin.last_value })),
    settled: !list.isPending && tiles.every((tile, i) => !pins[i]?.available || !tile.isPending),
  }
}
