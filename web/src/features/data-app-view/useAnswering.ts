import { useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useState } from 'react'
import type { DataAppReadiness } from '../data-app-detail/types'

const SECOND_LOOK_MS = 4000
const RECHECK_MS = 60_000
export const FRAME_GRACE_MS = 25_000

interface ReadinessClient {
  readiness: (
    slug: string,
    opts?: { serving?: boolean; signal?: AbortSignal },
  ) => Promise<DataAppReadiness>
}

function pause(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(resolve, ms)
    signal.addEventListener(
      'abort',
      () => {
        clearTimeout(timer)
        reject(signal.reason)
      },
      { once: true },
    )
  })
}

export function isAnswering(readiness: DataAppReadiness | undefined): boolean | null {
  if (!readiness || readiness.checked === false) return null
  return !(readiness.state === 'running' && !readiness.ready)
}

export function useAnswering(client: ReadinessClient, slug: string, enabled: boolean) {
  const [freshAfter, setFreshAfter] = useState(0)
  const [retriedAt, setRetriedAt] = useState(0)
  const query = useQuery({
    queryKey: ['data-app-answering', slug],
    enabled,
    retry: false,
    gcTime: 0,
    refetchInterval: enabled ? RECHECK_MS : false,
    queryFn: async ({ signal }) => {
      const first = await client.readiness(slug, { serving: true, signal })
      if (isAnswering(first) !== false) return first
      await pause(SECOND_LOOK_MS, signal)
      return client.readiness(slug, { serving: true, signal })
    },
  })
  const { refetch } = query
  useEffect(() => {
    if (!retriedAt) return
    const timer = setTimeout(() => void refetch(), SECOND_LOOK_MS)
    return () => clearTimeout(timer)
  }, [retriedAt, refetch])
  const recheck = useCallback(() => {
    setFreshAfter(Date.now())
    void refetch()
  }, [refetch])
  const fresh = query.dataUpdatedAt >= freshAfter
  return {
    answering: enabled && fresh ? isAnswering(query.data) : null,
    checking: query.isFetching,
    retry: () => {
      const now = Date.now()
      setFreshAfter(now)
      setRetriedAt(now)
    },
    recheck,
  }
}

export function useFrameGrace(
  loadStart: number | null,
  onExpire?: () => void,
  graceMs = FRAME_GRACE_MS,
): boolean {
  const [expiredFor, setExpiredFor] = useState<number | null>(null)
  useEffect(() => {
    if (loadStart === null) return
    const timer = setTimeout(
      () => {
        setExpiredFor(loadStart)
        onExpire?.()
      },
      Math.max(0, loadStart + graceMs - Date.now()),
    )
    return () => clearTimeout(timer)
  }, [loadStart, graceMs, onExpire])
  return loadStart !== null && expiredFor !== loadStart
}
