import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import type { DataAppReadiness } from '../data-app-detail/types'

const SECOND_LOOK_MS = 4000
const RECHECK_MS = 60_000

interface ReadinessClient {
  readiness: (slug: string, opts?: { serving?: boolean }) => Promise<DataAppReadiness>
}

export function isAnswering(readiness: DataAppReadiness | undefined): boolean | null {
  if (!readiness || readiness.checked === false) return null
  return !(readiness.state === 'running' && !readiness.ready)
}

export function useAnswering(client: ReadinessClient, slug: string, enabled: boolean) {
  const [retriedAt, setRetriedAt] = useState(0)
  const query = useQuery({
    queryKey: ['data-app-answering', slug],
    enabled,
    retry: false,
    gcTime: 0,
    refetchInterval: enabled ? RECHECK_MS : false,
    queryFn: async () => {
      const first = await client.readiness(slug, { serving: true })
      if (isAnswering(first) !== false) return first
      await new Promise((resolve) => setTimeout(resolve, SECOND_LOOK_MS))
      return client.readiness(slug, { serving: true })
    },
  })
  const { refetch } = query
  useEffect(() => {
    if (!retriedAt) return
    const timer = setTimeout(() => void refetch(), SECOND_LOOK_MS)
    return () => clearTimeout(timer)
  }, [retriedAt, refetch])
  const fresh = query.dataUpdatedAt > retriedAt
  return {
    answering: enabled && fresh ? isAnswering(query.data) : null,
    checking: query.isFetching,
    retry: () => setRetriedAt(Date.now()),
  }
}
