import { skipToken, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { ApiError } from '../../api/errors'
import { currentIdentity } from '../../api/identityChange'
import type { AdminDataSourcesClient } from './api'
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

type WatchedSync = {
  phase: 'in-flight' | 'unrecorded' | 'superseded' | 'finished'
  sync?: SyncRecord
}

function inaccessible(error: unknown) {
  return error instanceof ApiError && [401, 403, 404].includes(error.status)
}

export function useSyncWatch(
  client: AdminDataSourcesClient,
  connectionId: string | null,
  requestedJobId: string | null,
) {
  const queryClient = useQueryClient()
  const identity = currentIdentity()
  const receiptKey = useMemo(
    () => ['active-collection-sync', identity, connectionId],
    [identity, connectionId],
  )
  const requested = useMemo(
    () => ({ id: requestedJobId, identity: currentIdentity(), connectionId }),
    [requestedJobId, connectionId],
  )
  const { data: sharedJobId } = useQuery<string | null>({
    queryKey: receiptKey,
    queryFn: skipToken,
    gcTime: Infinity,
  })
  const issuedId = requested.identity === identity ? requested.id : null
  const observedId = issuedId ?? sharedJobId ?? null
  const [seen, setSeen] = useState({ key: receiptKey, id: observedId })
  if (seen.key !== receiptKey || (observedId !== null && observedId !== seen.id))
    setSeen({ key: receiptKey, id: observedId })
  const jobId = observedId ?? (seen.key === receiptKey ? seen.id : null)
  useEffect(() => {
    if (issuedId && connectionId) queryClient.setQueryData(receiptKey, issuedId)
  }, [issuedId, connectionId, receiptKey, queryClient])
  const watching = connectionId !== null && jobId !== null
  const query = useQuery({
    queryKey: ['collection-sync-job', identity, connectionId, jobId],
    enabled: watching,
    retry: false,
    queryFn: async (): Promise<WatchedSync> => {
      const job = await client.documentReaderJob(jobId!)
      if (job.status === 'queued' || job.status === 'running') return { phase: 'in-flight' }
      if (job.status === 'failed') {
        return {
          phase: 'finished',
          sync: {
            last_job_id: job.id,
            last_run_at: job.finished_at ?? undefined,
            last_error: job.error || 'The sync job failed.',
          },
        }
      }
      const connection = await client.connection(connectionId!)
      if (currentIdentity() === identity)
        queryClient.setQueryData(['admin-source-connection', connectionId], connection)
      const sync = syncRecord(connection)
      if (sync.last_job_id === job.id) return { phase: 'finished', sync }
      const newer =
        sync.last_job_id &&
        sync.last_run_at &&
        job.finished_at &&
        Date.parse(sync.last_run_at) > Date.parse(job.finished_at)
      return { phase: newer ? 'superseded' : 'unrecorded' }
    },
    refetchInterval: ({ state }) => {
      if (state.error) return inaccessible(state.error) ? false : 30_000
      if (state.data?.phase === 'in-flight') return state.dataUpdateCount < 12 ? 5000 : 30_000
      return false
    },
  })
  const phase = query.data?.phase
  const finished = watching && !query.isError && phase === 'finished'
  const expired = watching && (query.isPaused || query.isError)
  const superseded = watching && !query.isError && phase === 'superseded'
  const unrecorded = watching && !query.isError && phase === 'unrecorded'
  const running = watching && !expired && (!phase || phase === 'in-flight')
  useEffect(() => {
    if (!finished && !superseded && !unrecorded && !inaccessible(query.error)) return
    queryClient.setQueryData<string | null>(receiptKey, (current) =>
      current === jobId ? null : current,
    )
    void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'] })
  }, [finished, superseded, unrecorded, query.error, receiptKey, jobId, queryClient])
  return {
    sync: query.data?.sync ?? {},
    finished,
    superseded,
    unrecorded,
    running,
    pending:
      running || (watching && (query.isPaused || (query.isError && !inaccessible(query.error)))),
    expired,
  }
}
