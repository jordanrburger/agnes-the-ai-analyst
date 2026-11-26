import { useQuery } from '@tanstack/react-query'
import type { DataAppReadiness } from '../data-app-detail/types'

const SECOND_LOOK_MS = 4000
const RECHECK_MS = 60_000

interface ReadinessClient {
  readiness: (slug: string) => Promise<DataAppReadiness>
}

export function isAnswering(readiness: DataAppReadiness | undefined): boolean | null {
  if (!readiness || readiness.checked === false) return null
  return !(readiness.state === 'running' && !readiness.ready)
}

export function useAnswering(client: ReadinessClient, slug: string, enabled: boolean) {
  const query = useQuery({
    queryKey: ['data-app-answering', slug],
    enabled,
    retry: false,
    gcTime: 0,
    refetchInterval: enabled ? RECHECK_MS : false,
    queryFn: async () => {
      const first = await client.readiness(slug)
      if (isAnswering(first) !== false) return first
      await new Promise((resolve) => setTimeout(resolve, SECOND_LOOK_MS))
      return client.readiness(slug)
    },
  })
  return {
    answering: enabled ? isAnswering(query.data) : null,
    checking: query.isFetching,
    recheck: () => void query.refetch(),
  }
}
