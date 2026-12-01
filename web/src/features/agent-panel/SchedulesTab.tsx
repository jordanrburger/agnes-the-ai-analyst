import { Button, Switch } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import {
  LoadFailed,
  LongList,
  matchesAllTerms,
  QUICK_FILTER_THRESHOLD,
  ResourceChip,
  SidePanelSection,
  StateView,
  Timestamp,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { ApiError } from '../../api/errors'
import type { AgentSchedulesApi } from '../agent-schedules/api'
import { nextRunState } from '../agent-schedules/nextRunState'
import { TERMINAL_RUN_STATUSES, runOutcomeMessage } from '../agent-schedules/runs'
import { StatusMark } from '../../patterns/StatusMark'
import { runStatus } from '../../patterns/statusWords'
import type { ScheduleRow } from '../agent-schedules/types'
import { humanError } from '../../api/errorMessages'
import { builderRetired } from '../agents-list/model'

const SCHEDULES_KEY = ['agent-schedules'] as const
const REFRESH_MS = 60_000
const POLL_FIRST_MS = 1500
const POLL_MS = 3000
const POLL_MAX_ERRORS = 10
const ACTIVE_REFRESH_MS = 5000

interface LiveRun {
  runId: string
  status: string
  sessionId: string | null
  at: string | null
  slug: string
  name: string
  stale?: boolean
  stopped?: boolean
}

const isActive = (status: string | undefined) => status === 'queued' || status === 'running'
const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))

function effectiveLive(s: ScheduleRow, live: LiveRun | undefined): LiveRun | undefined {
  if (!live || TERMINAL_RUN_STATUSES.has(live.status)) return undefined
  const server = s.last_run
  if (!server) return live
  if (server.id === live.runId) return isActive(server.status) ? live : undefined
  const serverAt = server.started_at ?? ''
  return live.at && serverAt > live.at ? undefined : live
}

function lastRunView(s: ScheduleRow, live: LiveRun | undefined) {
  if (live)
    return {
      status: live.status,
      endReason: null,
      sessionId: live.sessionId,
      at: live.at,
      unknown: live.stopped ? 'stopped' : live.stale ? 'stale' : null,
    }
  if (s.last_run)
    return {
      status: s.last_run.status,
      endReason: s.last_run.end_reason ?? null,
      sessionId: s.last_run.session_id ?? null,
      at: s.last_run.started_at ?? s.last_run_at ?? null,
    }
  if (s.last_dispatch_status === 'enqueued' || s.last_dispatch_status === 'backlogged')
    return { status: null, endReason: null, sessionId: null, at: s.last_run_at ?? null }
  return null
}

function LastRunLine({ schedule, live }: { schedule: ScheduleRow; live: LiveRun | undefined }) {
  const view = lastRunView(schedule, live)
  if (!view) return <p className="tw:text-sm tw:text-muted-foreground">Hasn’t run yet.</p>
  if ('unknown' in view && view.unknown)
    return (
      <p className="tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-sm" aria-live="polite">
        <span>{view.unknown === 'stopped' ? 'Status unknown' : 'Running · status unknown'}</span>
      </p>
    )
  if (view.status === null)
    return (
      <p className="tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-sm">
        <span>Started</span>
        {view.at ? <Timestamp value={view.at} /> : null}
      </p>
    )
  return (
    <p className="tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-sm" aria-live="polite">
      <span>{isActive(view.status) ? 'Run' : 'Last run'}</span>
      <StatusMark {...runStatus(view.status, null, view.endReason)} />
      {view.at ? <Timestamp value={view.at} /> : null}
      {view.sessionId ? (
        <ResourceChip
          kind="app"
          glyph="doc"
          size="sm"
          name={isActive(view.status) ? 'Watch it' : 'View result'}
          href={`/chat?session=${encodeURIComponent(view.sessionId)}`}
        />
      ) : null}
    </p>
  )
}

function nextRunWords(s: ScheduleRow) {
  if (s.next_run_at) {
    const state = nextRunState(s.next_run_at)
    if (state === 'due') return 'Due now'
    return (
      <>
        {state === 'late' ? 'Late · ' : 'Next run '}
        <Timestamp value={s.next_run_at} />
      </>
    )
  }
  if (!s.enabled) return 'Off'
  if (s.agent_is_draft) return 'Agent is a draft'
  return null
}

function ScheduleItem({
  schedule,
  runsAvailable,
  switching,
  running,
  live,
  onToggle,
  onRunNow,
}: {
  schedule: ScheduleRow
  runsAvailable: boolean
  switching: boolean
  running: boolean
  live: LiveRun | undefined
  onToggle: (s: ScheduleRow) => void
  onRunNow: (s: ScheduleRow) => void
}) {
  const current = effectiveLive(schedule, live)
  const busy =
    (isActive(current?.status) && !current?.stopped) || isActive(schedule.last_run?.status)
  const next = nextRunWords(schedule)
  const cadence = schedule.schedule_label || schedule.schedule
  return (
    <SidePanelSection
      title={schedule.name}
      description={
        <>
          {cadence}
          {next ? <> · {next}</> : null}
        </>
      }
      end={
        <span className="tw:flex tw:items-center tw:gap-2">
          <span>{schedule.enabled ? 'On' : 'Off'}</span>
          <Switch
            aria-label={`${schedule.name} is ${schedule.enabled ? 'on' : 'off'}`}
            checked={schedule.enabled}
            disabled={switching}
            onCheckedChange={() => onToggle(schedule)}
          />
        </span>
      }
    >
      <LastRunLine schedule={schedule} live={current} />
      {runsAvailable ? (
        <div>
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabled={running || busy}
            onClick={() => onRunNow(schedule)}
          >
            {running ? 'Starting…' : busy ? 'Running…' : 'Run now'}
          </Button>
        </div>
      ) : null}
    </SidePanelSection>
  )
}

export function SchedulesTab({
  api,
  agentId,
  active = true,
}: {
  api: AgentSchedulesApi
  agentId: string
  active?: boolean
}) {
  const queryClient = useQueryClient()
  const [switching, setSwitching] = useState<readonly string[]>([])
  const [running, setRunning] = useState<readonly string[]>([])
  const [liveRuns, setLiveRuns] = useState<Readonly<Record<string, LiveRun>>>({})
  const alive = useRef(true)
  const activeRef = useRef(active)
  const liveRef = useRef(liveRuns)
  const polling = useRef(new Map<string, string>())
  const resume = useRef<() => void>(() => undefined)
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])

  const query = useQuery({
    queryKey: SCHEDULES_KEY,
    queryFn: api.list,
    refetchInterval: (q) =>
      !active
        ? false
        : q.state.data?.data.some((r) => isActive(r.last_run?.status))
          ? ACTIVE_REFRESH_MS
          : REFRESH_MS,
    refetchOnWindowFocus: active,
  })
  const refetchSchedules = query.refetch
  const wasActive = useRef(active)
  useEffect(() => {
    if (active && !wasActive.current) void refetchSchedules()
    wasActive.current = active
  }, [active, refetchSchedules])
  const invalidate = () => queryClient.invalidateQueries({ queryKey: SCHEDULES_KEY })

  const toggle = useMutation({
    onMutate: (s: ScheduleRow) => setSwitching((now) => [...now, s.id]),
    onSettled: (_r, _e, s: ScheduleRow) => setSwitching((now) => now.filter((id) => id !== s.id)),
    mutationFn: (s: ScheduleRow) =>
      api.update(s.agent_slug as string, s.id, { enabled: !s.enabled }),
    onSuccess: (_r, s: ScheduleRow) => {
      toast(s.enabled ? 'Schedule switched off' : 'Schedule switched on', 'success')
      return invalidate()
    },
    onError: (e: Error) => toast('Update failed: ' + humanError(e), 'error'),
  })

  const patchLive = (id: string, runId: string, patch: Partial<LiveRun>) =>
    setLiveRuns((now) =>
      now[id]?.runId === runId ? { ...now, [id]: { ...now[id], ...patch } } : now,
    )

  const startPoll = (id: string, entry: LiveRun) => {
    if (polling.current.get(id) === entry.runId) return
    polling.current.set(id, entry.runId)
    const { runId, slug, name } = entry
    const keep = () => alive.current && activeRef.current && polling.current.get(id) === runId
    void (async () => {
      let errors = 0
      let first = true
      try {
        while (keep()) {
          await sleep(first ? POLL_FIRST_MS : POLL_MS)
          first = false
          if (!keep()) return
          try {
            const run = await api.getRun(slug, runId)
            if (!keep()) return
            errors = 0
            patchLive(id, runId, {
              status: run.status,
              sessionId: run.session_id ?? null,
              at: run.started_at ?? undefined,
              stale: false,
              stopped: false,
            })
            if (TERMINAL_RUN_STATUSES.has(run.status)) {
              const outcome = runOutcomeMessage(name, run)
              toast(outcome.text, outcome.kind)
              void invalidate()
              return
            }
          } catch (e) {
            if (!keep()) return
            errors += 1
            const gone = e instanceof ApiError && e.status === 404
            if (gone || errors >= POLL_MAX_ERRORS) {
              patchLive(id, runId, { stale: true, stopped: true })
              return
            }
            patchLive(id, runId, { stale: true })
          }
        }
      } finally {
        if (polling.current.get(id) === runId) polling.current.delete(id)
      }
    })()
  }

  const resumePolling = () => {
    for (const [id, entry] of Object.entries(liveRef.current)) {
      if (TERMINAL_RUN_STATUSES.has(entry.status)) continue
      if (entry.stopped) patchLive(id, entry.runId, { stopped: false })
      startPoll(id, { ...entry, stopped: false })
    }
  }

  useEffect(() => {
    liveRef.current = liveRuns
    activeRef.current = active
    resume.current = resumePolling
  })

  useEffect(() => {
    if (!active) return
    resume.current()
    const onFocus = () => resume.current()
    window.addEventListener('focus', onFocus)
    return () => window.removeEventListener('focus', onFocus)
  }, [active])

  const runNow = useMutation({
    onMutate: (s: ScheduleRow) => setRunning((now) => [...now, s.id]),
    onSettled: (_r, _e, s: ScheduleRow) => setRunning((now) => now.filter((id) => id !== s.id)),
    mutationFn: (s: ScheduleRow) => api.runNow(s.agent_slug as string, s.id),
    onSuccess: (result, s: ScheduleRow) => {
      toast('Run started', 'success')
      const slug = s.agent_slug
      if (result.run_id && slug) {
        const runId = result.run_id
        const entry: LiveRun = {
          runId,
          status: 'queued',
          sessionId: null,
          at: new Date().toISOString(),
          slug,
          name: s.name,
        }
        setLiveRuns((now) => ({ ...now, [s.id]: entry }))
        startPoll(s.id, entry)
      }
      return invalidate()
    },
    onError: (e: Error) => {
      if (e instanceof ApiError && e.status === 409) {
        toast('This schedule is already running.', 'success')
        return invalidate()
      }
      toast('Could not start run: ' + humanError(e), 'error')
    },
  })

  if (query.isPending) return <StateView state="loading" message="Loading schedules…" />
  if (query.error) return <LoadFailed what="the schedules" query={query} />
  const rows = query.data.data.filter((s) => s.agent_id === agentId && s.agent_slug)
  if (rows.length === 0)
    return (
      <StateView
        state="empty"
        message={
          builderRetired()
            ? 'This agent has no schedules. Add one in its panel or with agnes agent schedule add.'
            : 'This agent has no schedules. Add one in the agent builder or with agnes agent schedule add.'
        }
      />
    )
  return (
    <LongList
      rows={rows}
      noun={{ one: 'schedule', other: 'schedules' }}
      searchFrom={QUICK_FILTER_THRESHOLD}
      matches={(s, term) => matchesAllTerms([s.name, s.schedule_label ?? '', s.schedule], term)}
    >
      {(visible, state) =>
        state === 'nothing_found' ? (
          <StateView state="nothing_found" message="Nothing matches your search." />
        ) : (
          <div className="tw:flex tw:flex-col tw:gap-6">
            {visible.map((s) => (
              <ScheduleItem
                key={s.id}
                schedule={s}
                runsAvailable={query.data.runs_available}
                switching={switching.includes(s.id)}
                running={running.includes(s.id)}
                live={liveRuns[s.id]}
                onToggle={(row) => toggle.mutate(row)}
                onRunNow={(row) => runNow.mutate(row)}
              />
            ))}
          </div>
        )
      }
    </LongList>
  )
}
