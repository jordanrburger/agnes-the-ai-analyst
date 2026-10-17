import { Button, Switch } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import {
  LongList,
  matchesAllTerms,
  QUICK_FILTER_THRESHOLD,
  SidePanelSection,
  StateView,
  Timestamp,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import type { AgentSchedulesApi } from '../agent-schedules/api'
import { nextRunState } from '../agent-schedules/nextRunState'
import { followRun, runOutcomeMessage } from '../agent-schedules/runs'
import type { ScheduleRow } from '../agent-schedules/types'

const SCHEDULES_KEY = ['agent-schedules'] as const
const REFRESH_MS = 60_000
const FOLLOW = { firstDelayMs: 2000, delayMs: 3000, maxTries: 200 }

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
  onToggle,
  onRunNow,
}: {
  schedule: ScheduleRow
  runsAvailable: boolean
  switching: boolean
  running: boolean
  onToggle: (s: ScheduleRow) => void
  onRunNow: (s: ScheduleRow) => void
}) {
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
            size="small"
            aria-label={`${schedule.name} is ${schedule.enabled ? 'on' : 'off'}`}
            checked={schedule.enabled}
            disabled={switching}
            onCheckedChange={() => onToggle(schedule)}
          />
        </span>
      }
    >
      {runsAvailable ? (
        <div>
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabled={running}
            onClick={() => onRunNow(schedule)}
          >
            {running ? 'Starting…' : 'Run now'}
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
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])

  const query = useQuery({
    queryKey: SCHEDULES_KEY,
    queryFn: api.list,
    refetchInterval: active ? REFRESH_MS : false,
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
    onError: (e: Error) => toast('Update failed: ' + e.message, 'error'),
  })

  const runNow = useMutation({
    onMutate: (s: ScheduleRow) => setRunning((now) => [...now, s.id]),
    onSettled: (_r, _e, s: ScheduleRow) => setRunning((now) => now.filter((id) => id !== s.id)),
    mutationFn: (s: ScheduleRow) => api.runNow(s.agent_slug as string, s.id),
    onSuccess: (result, s: ScheduleRow) => {
      toast('Run started', 'success')
      const slug = s.agent_slug
      if (result.run_id && slug) {
        const runId = result.run_id
        void followRun(() => api.getRun(slug, runId), {
          ...FOLLOW,
          isCancelled: () => !alive.current,
        }).then((run) => {
          if (!run || !alive.current) return
          const outcome = runOutcomeMessage(s.name, run)
          toast(outcome.text, outcome.kind)
          void invalidate()
        })
      }
      return invalidate()
    },
    onError: (e: Error) => toast('Could not start run: ' + e.message, 'error'),
  })

  if (query.isPending) return <StateView state="loading" message="Loading schedules…" />
  if (query.error)
    return <StateView state="failed" message="Couldn’t load the schedules. Try again." />
  const rows = query.data.data.filter((s) => s.agent_id === agentId && s.agent_slug)
  if (rows.length === 0)
    return (
      <StateView
        state="empty"
        message="This agent has no schedules. Add one in the agent builder or with agnes agent schedule add."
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
