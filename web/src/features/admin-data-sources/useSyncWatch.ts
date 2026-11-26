import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import type { AdminDataSourcesClient } from './api'
import { SYNC_WATCH_LIMIT_MS, SYNC_WATCH_MS } from './googleDrive'
import type { SourceConnection } from './types'

export interface SyncRecord {
  last_run_at?: string
  last_job_id?: string | null
  last_error?: string | null
  last_result?: {
    added: number
    updated: number
    unchanged: number
    deleted: number
    failed_count: number
  }
}

export function syncRecord(connection: SourceConnection | undefined): SyncRecord {
  const config = connection?.config
  const sync =
    config && typeof config === 'object' ? (config as { sync?: unknown }).sync : undefined
  return sync && typeof sync === 'object' ? (sync as SyncRecord) : {}
}

export function useSyncWatch(
  client: AdminDataSourcesClient,
  connectionId: string | null,
  jobId: string | null,
) {
  const queryClient = useQueryClient()
  const [expired, setExpired] = useState(false)
  useEffect(() => {
    setExpired(false)
    if (jobId === null) return
    const timer = setTimeout(() => setExpired(true), SYNC_WATCH_LIMIT_MS)
    return () => clearTimeout(timer)
  }, [jobId])
  const watching = connectionId !== null && jobId !== null
  const query = useQuery({
    queryKey: ['admin-source-connection', connectionId],
    queryFn: () => client.connection(connectionId ?? ''),
    enabled: watching,
    refetchInterval: (q) =>
      expired || syncRecord(q.state.data).last_job_id === jobId ? false : SYNC_WATCH_MS,
  })
  const sync = syncRecord(query.data)
  const finished = watching && sync.last_job_id === jobId
  useEffect(() => {
    if (finished) void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
  }, [finished, queryClient])
  return {
    sync,
    finished,
    running: watching && !finished && !expired,
    expired: watching && expired,
  }
}
