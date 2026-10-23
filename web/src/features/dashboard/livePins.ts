import { useQueries, useQuery } from '@tanstack/react-query'
import { PINS_KEY, type HomePin, type homeDashboardApi } from './api'

type Client = ReturnType<typeof homeDashboardApi>

export function tileQuery(client: Client, pin: HomePin) {
  return {
    queryKey: ['home-dashboard', 'tile', pin.artifact_id, pin.query_name],
    queryFn: () => client.tileData(pin.artifact_id, pin.query_name),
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
