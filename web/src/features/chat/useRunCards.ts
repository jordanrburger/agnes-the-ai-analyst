import { announceScroll } from './useStickToBottom'
import { useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { RunCardData, RunCardHandlers, RunCardItem } from '../agent-conversation/runCardModel'
import type { TranscriptItem } from './model'
import { toast } from '../../patterns/toast'
import { errorCode, errorStatus, type chatApi } from './api'
import {
  RUN_PENDING_GIVE_UP_MS,
  RUN_POLL_MS,
  RUN_PULSE_MS,
  RUN_WORKING_GIVE_UP_MS,
  RUN_WORKING_POLL_MS,
  entryHolding,
  entryType,
  groupRuns,
  isStuck,
  momentMs,
  postedRunId,
  replyHeadline,
  type RunEntry,
  type RunRow,
} from './runCards'

export interface RunCardView {
  entry: RunEntry
  card: RunCardData
  handlers: RunCardHandlers
  pulsing: boolean
}

export interface RunCards {
  views: RunCardView[]
  detail: Pick<RunCardView, 'card' | 'handlers'> | null
  showRun: (runId: string) => void
  settled: boolean
}

const stopMessage = (error: unknown): { kind: 'info' | 'error'; text: string } => {
  const code = errorCode(error)
  if (code === 'run_already_finished') return { kind: 'info', text: 'It already finished.' }
  if (code === 'feature_disabled') {
    return {
      kind: 'error',
      text: 'Stopping runs is turned off on this instance. Ask an admin to stop it.',
    }
  }
  if (errorStatus(error) === 404) {
    return {
      kind: 'error',
      text: "Could not stop the run. It is gone, or it isn't yours to stop.",
    }
  }
  return { kind: 'error', text: 'Could not stop the run. Try again in a moment.' }
}

const useMinuteClock = (): number => {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 60_000)
    return () => window.clearInterval(timer)
  }, [])
  return now
}

export const useRunCards = ({
  client,
  agentRef,
  scheduleAgent = null,
  sessionId,
  live,
  admin,
  transcript,
  turnInFlight,
  backgroundRuns = false,
  detailRun = null,
  reconcile,
  onAsk,
  onDetails,
  onMissing,
  onOpenConversation,
  coveredRuns,
}: {
  client: ReturnType<typeof chatApi>
  agentRef: string | null
  scheduleAgent?: string | null
  sessionId: string | null
  live: boolean
  admin: boolean
  transcript: readonly TranscriptItem[]
  turnInFlight: boolean
  backgroundRuns?: boolean
  detailRun?: RunRow | null
  reconcile: (sessionId: string) => Promise<boolean>
  onAsk: (item: RunCardItem) => void
  onDetails: (runId: string) => void
  onMissing: (runId: string) => void
  onOpenConversation: (sessionId: string) => void
  coveredRuns?: ReadonlySet<string>
}): RunCards => {
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(new Set())
  const [collapsedDetail, setCollapsedDetail] = useState<string | null>(null)
  const [working, setWorking] = useState<ReadonlyMap<string, { since: number; after: number }>>(
    new Map(),
  )
  const [stopping, setStopping] = useState<ReadonlySet<string>>(new Set())
  const [pulse, setPulse] = useState<string | null>(null)
  const [pendingRun, setPendingRun] = useState<string | null>(null)
  const looked = useRef<string | null>(null)
  const now = useMinuteClock()

  const query = useQuery({
    queryKey: ['chat', 'agent-runs', agentRef, sessionId],
    queryFn: () => client.agentRuns(agentRef ?? '', sessionId),
    enabled: agentRef !== null,
    retry: false,
    refetchOnWindowFocus: true,
    meta: { errorShownInline: true },
    refetchInterval: (state) => {
      if (!live || state.state.error || document.visibilityState === 'hidden') return false
      const items = state.state.data?.items ?? []
      const busy =
        working.size > 0 ||
        stopping.size > 0 ||
        items.some((item) => item.live && !isStuck(item, Date.now()))
      return busy ? RUN_WORKING_POLL_MS : RUN_POLL_MS
    },
  })
  const refetch = query.refetch
  const items = useMemo<RunRow[]>(
    () => (agentRef && !query.error ? (query.data?.items ?? []) : []),
    [agentRef, query.data, query.error],
  )
  const entries = useMemo(() => groupRuns(items, transcript), [items, transcript])
  const busy =
    turnInFlight ||
    transcript.some(
      (item) =>
        item.kind === 'message' &&
        (item.message.streaming === true ||
          (item.message.role === 'user' && item.message.status === 'sending')),
    )

  useEffect(() => {
    if (
      !agentRef ||
      !sessionId ||
      !live ||
      (busy && !backgroundRuns) ||
      !query.isSuccess ||
      query.isFetching ||
      document.visibilityState === 'hidden'
    )
      return
    void reconcile(sessionId)
  }, [
    agentRef,
    sessionId,
    live,
    busy,
    backgroundRuns,
    query.isSuccess,
    query.isFetching,
    query.dataUpdatedAt,
    reconcile,
  ])

  useEffect(() => {
    setExpanded(new Set())
    setCollapsedDetail(null)
    setWorking(new Map())
    setStopping(new Set())
  }, [agentRef, sessionId])

  useEffect(() => {
    setWorking((current) => {
      const next = new Map(current)
      for (const [scheduleId, mark] of current) {
        const arrived = items.some(
          (item) => item.schedule_id === scheduleId && momentMs(item) > mark.after,
        )
        if (arrived || Date.now() - mark.since > RUN_WORKING_GIVE_UP_MS) next.delete(scheduleId)
      }
      return next.size === current.size ? current : next
    })
    setStopping((current) => {
      const next = new Set(
        [...current].filter((id) => {
          const item = detailRun?.run_id === id ? detailRun : items.find((i) => i.run_id === id)
          return item === undefined || item.live
        }),
      )
      return next.size === current.size ? current : next
    })
  }, [items, detailRun])

  const toggleDetail = useCallback((runId: string) => {
    setCollapsedDetail((current) => (current === runId ? null : runId))
  }, [])

  const toggle = useCallback((key: string) => {
    setExpanded((current) => {
      const next = new Set(current)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }, [])

  const runAgain = useCallback(
    async (item: RunCardItem) => {
      const scheduleId = item.schedule_id
      if (!scheduleId) return
      if (!scheduleAgent) {
        toast.error('Could not start the run. Try again in a moment.')
        return
      }
      setWorking((current) =>
        new Map(current).set(scheduleId, { since: Date.now(), after: momentMs(item) }),
      )
      try {
        await client.runNow(scheduleAgent, scheduleId)
      } catch (error: unknown) {
        if (errorStatus(error) !== 409) {
          setWorking((current) => {
            const next = new Map(current)
            next.delete(scheduleId)
            return next
          })
          toast.error('Could not start the run. Try again in a moment.')
          return
        }
      }
      void refetch()
    },
    [scheduleAgent, client, refetch],
  )

  const stop = useCallback(
    async (item: RunCardItem) => {
      if (!item.run_id || stopping.has(item.run_id)) return
      setStopping((current) => new Set(current).add(item.run_id))
      try {
        await client.cancelRun(item.run_id)
      } catch (error: unknown) {
        setStopping((current) => {
          const next = new Set(current)
          next.delete(item.run_id)
          return next
        })
        const message = stopMessage(error)
        if (message.kind === 'info') toast.info(message.text)
        else toast.error(message.text)
        if (errorCode(error) === 'run_already_finished') void refetch()
        return
      }
      toast.success('Stopping the run. It ends at its next safe point.')
      void refetch()
    },
    [client, refetch, stopping],
  )

  const showRun = useCallback(
    (runId: string) => {
      if (!runId) return
      if (!agentRef) {
        onMissing(runId)
        return
      }
      looked.current = null
      setPulse(null)
      setPendingRun(runId)
    },
    [agentRef, onMissing],
  )

  useEffect(() => {
    if (!pendingRun) return
    const timer = window.setTimeout(() => {
      setPendingRun(null)
      onMissing(pendingRun)
    }, RUN_PENDING_GIVE_UP_MS)
    return () => window.clearTimeout(timer)
  }, [pendingRun, onMissing])

  useEffect(() => {
    if (!pulse) return
    let frame = 0
    let grown: ResizeObserver | null = null
    const scroll = () => {
      const nodes = document.querySelectorAll<HTMLElement>('[data-run-ids]')
      const node = [...nodes].find((el) => (el.dataset.runIds ?? '').split(' ').includes(pulse))
      if (node) {
        announceScroll(node)
        node.scrollIntoView({
          block: 'start',
          behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches
            ? 'auto'
            : 'smooth',
        })
        if (typeof ResizeObserver === 'undefined') return
        let height = node.getBoundingClientRect().height
        grown = new ResizeObserver(() => {
          const next = node.getBoundingClientRect().height
          if (Math.abs(next - height) < 1) return
          height = next
          announceScroll(node)
          node.scrollIntoView({ block: 'start', behavior: 'auto' })
        })
        grown.observe(node)
      } else frame = window.requestAnimationFrame(scroll)
    }
    frame = window.requestAnimationFrame(scroll)
    const timer = window.setTimeout(() => setPulse(null), RUN_PULSE_MS)
    return () => {
      window.cancelAnimationFrame(frame)
      grown?.disconnect()
      window.clearTimeout(timer)
    }
  }, [pulse])

  useEffect(() => {
    if (!pendingRun || !agentRef) return
    const posted = transcript.some(
      (item) => item.kind === 'message' && postedRunId(item.message) === pendingRun,
    )
    const entry = entryHolding(entries, pendingRun)
    if (posted || (entry && query.isSuccess && !query.isFetching)) {
      setPendingRun(null)
      const folded = entry && entry.runIds.length > 1
      if (
        entry &&
        ((folded && (entry.type === 'quiet' || entry.type === 'failed')) ||
          (!folded && entry.runIds.some((id) => coveredRuns?.has(id) === true)))
      ) {
        setExpanded((current) => new Set(current).add(entry.key))
      }
      setPulse(pendingRun)
      return
    }
    if (pendingRun && agentRef && query.isError) {
      setPendingRun(null)
      onMissing(pendingRun)
      return
    }
    if (!pendingRun || !agentRef || !query.isSuccess || query.isFetching) return
    const key = `${sessionId ?? ''}:${pendingRun}`
    const missing = pendingRun
    if (looked.current === key) {
      setPendingRun(null)
      onMissing(missing)
      return
    }
    looked.current = key
    client.runConversation(agentRef, pendingRun).then(
      (found) => {
        if (found.session_id !== sessionId) onOpenConversation(found.session_id)
        else void refetch()
      },
      () => {
        setPendingRun(null)
        onMissing(missing)
      },
    )
  }, [
    pendingRun,
    agentRef,
    coveredRuns,
    query.isSuccess,
    query.isError,
    query.isFetching,
    entries,
    transcript,
    sessionId,
    client,
    onOpenConversation,
    onMissing,
    refetch,
  ])

  const handlers = useMemo<RunCardHandlers>(
    () => ({
      onAsk: (item) => onAsk({ ...item, headline: replyHeadline(item) }),
      onDetails,
      onRunAgain: (item) => void runAgain(item),
      onStop: (item) => void stop(item),
      onToggle: () => {},
    }),
    [onAsk, onDetails, runAgain, stop],
  )

  const views = useMemo<RunCardView[]>(
    () =>
      entries.flatMap((entry) => {
        const last = entry.items[entry.items.length - 1]
        if (!last) return []
        const scheduleBusy =
          !!last.schedule_id && items.some((i) => i.live && i.schedule_id === last.schedule_id)
        return [
          {
            entry,
            pulsing: pulse !== null && entry.runIds.includes(pulse),
            card: {
              type: entry.type,
              items: entry.items,
              expanded: expanded.has(entry.key),
              working: !!(last.schedule_id && working.has(last.schedule_id)),
              busy: scheduleBusy,
              stopping: stopping.has(last.run_id),
              live,
              admin,
              covered: entry.runIds.some((id) => coveredRuns?.has(id) === true),
              now,
            },
            handlers: {
              ...handlers,
              onToggle: () => toggle(entry.key),
            },
          },
        ]
      }),
    [
      entries,
      items,
      expanded,
      working,
      stopping,
      pulse,
      live,
      admin,
      coveredRuns,
      now,
      handlers,
      toggle,
    ],
  )

  const detail = detailRun
    ? {
        card: {
          type: entryType(detailRun),
          items: [detailRun],
          expanded: collapsedDetail !== detailRun.run_id,
          working: !!(detailRun.schedule_id && working.has(detailRun.schedule_id)),
          stopping: stopping.has(detailRun.run_id),
          live,
          admin,
          now,
        },
        handlers: { ...handlers, onToggle: () => toggleDetail(detailRun.run_id) },
      }
    : null

  return { views, detail, showRun, settled: agentRef === null || query.status !== 'pending' }
}
