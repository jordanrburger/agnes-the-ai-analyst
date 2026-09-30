import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { useToasts } from '../../components/Toaster'
import { RegistryBusyError, syncApi } from './api'
import type { JobRecord, TableRegistryRow } from './types'

export type SyncBadgeState = 'idle' | 'running'

const POLL_BUSY_MS = 3000
const POLL_IDLE_MS = 5000

export function useSyncPage(api: ApiClient) {
  const client = useMemo(() => syncApi(api), [api])
  const { toasts, toast } = useToasts()

  const [rows, setRows] = useState<TableRegistryRow[] | undefined>(undefined)
  const [loadError, setLoadError] = useState<Error | undefined>(undefined)
  const [lastRefresh, setLastRefresh] = useState<Date | null>(null)
  const [badge, setBadge] = useState<SyncBadgeState>('idle')
  const [runSummaryJob, setRunSummaryJob] = useState<JobRecord | null>(null)
  const [jobError, setJobError] = useState<string | null>(null)
  const [triggering, setTriggering] = useState(false)
  const [downloadingIds, setDownloadingIds] = useState<readonly string[]>([])

  const registryLoadedRef = useRef(false)
  const wasSyncingRef = useRef(false)
  const statusPendingRef = useRef(false)
  const lastJobIdRef = useRef<string | null>(null)
  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const mountedRef = useRef(true)

  const loadRegistry = useCallback(async () => {
    try {
      const nextRows = await client.registry()
      if (!mountedRef.current) return
      setRows(nextRows)
      setLoadError(undefined)
      registryLoadedRef.current = true
      setLastRefresh(new Date())
    } catch (e) {
      registryLoadedRef.current = false
      if (e instanceof RegistryBusyError) return
      const error = e instanceof Error ? e : new Error(String(e))
      if (!mountedRef.current) return
      setLoadError(error)
      toast('Failed to load tables: ' + error.message, 'error')
    }
  }, [client, toast])

  const reportJobOutcome = useCallback(async () => {
    const jobId = lastJobIdRef.current
    if (!jobId) return
    try {
      const job = await client.job(jobId)
      if (job.status === 'queued' || job.status === 'running') return
      lastJobIdRef.current = null
      if (!mountedRef.current) return
      setRunSummaryJob(job)
      if (job.status === 'failed' || job.error) {
        setJobError(
          'Last sync failed: ' + (job.error || 'see the table errors below and the server log.'),
        )
        toast('Sync failed', 'error')
      }
    } catch {
      lastJobIdRef.current = null
    }
  }, [client, toast])

  const checkStatus = useCallback(async () => {
    if (statusPendingRef.current) return
    statusPendingRef.current = true
    clearTimeout(pollTimerRef.current)
    try {
      const status = await client.status()
      const finished = wasSyncingRef.current && !status.locked
      wasSyncingRef.current = status.locked
      if (status.locked || finished || !registryLoadedRef.current) await loadRegistry()
      if (!status.locked && (finished || lastJobIdRef.current)) await reportJobOutcome()
      const syncing = wasSyncingRef.current || !!lastJobIdRef.current
      if (mountedRef.current) setBadge(syncing ? 'running' : 'idle')
    } catch (e) {
      void e
    } finally {
      statusPendingRef.current = false
      const delay = wasSyncingRef.current || lastJobIdRef.current ? POLL_BUSY_MS : POLL_IDLE_MS
      pollTimerRef.current = setTimeout(checkStatus, delay)
    }
  }, [client, loadRegistry, reportJobOutcome])

  useEffect(() => {
    mountedRef.current = true
    checkStatus()
    return () => {
      mountedRef.current = false
      clearTimeout(pollTimerRef.current)
    }
  }, [checkStatus])

  const trigger = useCallback(
    async (tables?: string[]) => {
      const setBusy = tables
        ? (busy: boolean) =>
            setDownloadingIds((current) =>
              busy ? [...current, ...tables] : current.filter((id) => !tables.includes(id)),
            )
        : setTriggering
      setBusy(true)
      try {
        const result = await client.trigger(tables)
        if (result.alreadyRunning) {
          toast(
            result.jobId
              ? 'Sync already running (job ' + result.jobId + ')'
              : 'Sync already running',
            '',
          )
        } else {
          const label = tables ? 'Download started for ' + tables.join(', ') : 'Sync started'
          toast(result.jobId ? label + ' (job ' + result.jobId + ')' : label, 'success')
        }
        if (result.jobId) lastJobIdRef.current = result.jobId
        await checkStatus()
      } catch (e) {
        const error = e instanceof Error ? e : new Error(String(e))
        toast((tables ? 'Download failed: ' : 'Trigger failed: ') + error.message, 'error')
      } finally {
        setBusy(false)
      }
    },
    [client, checkStatus, toast],
  )

  return {
    rows,
    isPending: rows === undefined,
    isError: loadError !== undefined,
    error: loadError,
    lastRefresh,
    badge,
    runSummaryJob,
    jobError,
    triggering,
    downloadingIds,
    trigger,
    toasts,
  }
}
