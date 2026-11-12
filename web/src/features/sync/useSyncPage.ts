import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import { ApiError } from '../../api/errors'
import { RegistryBusyError, syncApi } from './api'
import type { JobRecord, TableRegistryRow } from './types'
import { humanError } from '../../api/errorMessages'

export type SyncBadgeState = 'idle' | 'running'

const POLL_BUSY_MS = 3000
const POLL_IDLE_MS = 5000
const CANCELLED_BY_ADMIN = 'cancelled_by_admin'

export function useSyncPage(api: ApiClient) {
  const client = useMemo(() => syncApi(api), [api])

  const [rows, setRows] = useState<TableRegistryRow[] | undefined>(undefined)
  const [loadError, setLoadError] = useState<Error | undefined>(undefined)
  const [lastRefresh, setLastRefresh] = useState<Date | null>(null)
  const [badge, setBadge] = useState<SyncBadgeState>('idle')
  const [runSummaryJob, setRunSummaryJob] = useState<JobRecord | null>(null)
  const [jobError, setJobError] = useState<string | null>(null)
  const [triggering, setTriggering] = useState(false)
  const [downloadingIds, setDownloadingIds] = useState<readonly string[]>([])
  const [cancelEnabled, setCancelEnabled] = useState(false)
  const [liveJob, setLiveJob] = useState<JobRecord | null>(null)
  const [cancelling, setCancelling] = useState(false)

  const registryLoadedRef = useRef(false)
  const wasSyncingRef = useRef(false)
  const statusPendingRef = useRef(false)
  const lastJobIdRef = useRef<string | null>(null)
  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const mountedRef = useRef(true)
  const triggeringRef = useRef(false)
  const triggerSeqRef = useRef(0)
  const acceptedSeqRef = useRef(0)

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
      toast('Failed to load tables: ' + humanError(error), 'error')
    }
  }, [client])

  const reportJobOutcome = useCallback(async (): Promise<boolean> => {
    const jobId = lastJobIdRef.current
    if (!jobId) return false
    try {
      const job = await client.job(jobId)
      if (job.status === 'queued' || job.status === 'running') return false
      if (lastJobIdRef.current !== jobId) return false
      lastJobIdRef.current = null
      if (!mountedRef.current) return true
      if (job.error === CANCELLED_BY_ADMIN) {
        setRunSummaryJob(null)
        setJobError(null)
        return true
      }
      setRunSummaryJob(job)
      if (job.status === 'failed' || job.error) {
        setJobError(
          'Last sync failed: ' + (job.error || 'see the table errors below and the server log.'),
        )
        toast('Sync failed', 'error')
      } else {
        setJobError(null)
      }
      return true
    } catch (e) {
      if (
        e instanceof ApiError &&
        e.status >= 400 &&
        e.status < 500 &&
        lastJobIdRef.current === jobId
      ) {
        lastJobIdRef.current = null
      }
      return false
    }
  }, [client])

  const checkStatus = useCallback(async () => {
    if (statusPendingRef.current || !mountedRef.current) return
    statusPendingRef.current = true
    clearTimeout(pollTimerRef.current)
    try {
      const status = await client.status()
      const finished = wasSyncingRef.current && !status.locked
      wasSyncingRef.current = status.locked
      if (!mountedRef.current) return
      setCancelEnabled(status.cancel_enabled)
      const live = status.cancel_enabled ? await client.liveJob() : null
      if (!mountedRef.current) return
      setLiveJob(live)
      const registryRefreshed = status.locked || finished || !registryLoadedRef.current
      if (registryRefreshed) await loadRegistry()
      if (!mountedRef.current) return
      if (!status.locked && (finished || lastJobIdRef.current)) {
        const jobFinished = await reportJobOutcome()
        if (jobFinished && !registryRefreshed && mountedRef.current) await loadRegistry()
      }
      const syncing = wasSyncingRef.current || !!lastJobIdRef.current
      if (mountedRef.current) setBadge(syncing ? 'running' : 'idle')
    } catch (e) {
      void e
    } finally {
      statusPendingRef.current = false
      if (mountedRef.current) {
        const delay = wasSyncingRef.current || lastJobIdRef.current ? POLL_BUSY_MS : POLL_IDLE_MS
        pollTimerRef.current = setTimeout(checkStatus, delay)
      }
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
      if (!tables) {
        if (triggeringRef.current) return
        triggeringRef.current = true
      }
      const seq = ++triggerSeqRef.current
      setBusy(true)
      try {
        const result = await client.trigger(tables)
        if (!mountedRef.current) return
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
        if (result.jobId && seq > acceptedSeqRef.current) {
          acceptedSeqRef.current = seq
          if (result.jobId !== lastJobIdRef.current) {
            lastJobIdRef.current = result.jobId
            setJobError(null)
            setRunSummaryJob(null)
          }
        }
        await checkStatus()
      } catch (e) {
        const error = e instanceof Error ? e : new Error(String(e))
        toast((tables ? 'Download failed: ' : 'Trigger failed: ') + humanError(error), 'error')
      } finally {
        if (!tables) triggeringRef.current = false
        if (mountedRef.current) setBusy(false)
      }
    },
    [client, checkStatus],
  )

  const cancel = useCallback(
    async (jobId: string): Promise<boolean> => {
      setCancelling(true)
      try {
        const result = await client.cancel(jobId)
        if (!mountedRef.current) return true
        toast(result.message, 'success')
        setLiveJob(null)
        await checkStatus()
        return true
      } catch (e) {
        const error = e instanceof Error ? e : new Error(String(e))
        toast('Could not cancel the sync: ' + humanError(error), 'error')
        await checkStatus()
        return false
      } finally {
        if (mountedRef.current) setCancelling(false)
      }
    },
    [client, checkStatus],
  )

  return {
    rows,
    isPending: rows === undefined && loadError === undefined,
    isError: rows === undefined && loadError !== undefined,
    error: loadError,
    lastRefresh,
    badge,
    runSummaryJob,
    jobError,
    triggering,
    downloadingIds,
    trigger,
    cancelEnabled,
    liveJob,
    cancelling,
    cancel,
  }
}
