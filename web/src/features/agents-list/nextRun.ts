import { isStuck } from '../agent-schedules/attention'
import type { ScheduleRow } from '../agent-schedules/types'
import type { StatusTone } from '../../patterns/statusWords'
import { agentProblem, type AgentIndexRow } from './model'
import { elapsed, whenShort } from './when'

export interface ScheduledAgent {
  agent: AgentIndexRow
  next: string | null
  running: boolean
  stuckSince: string | null
  problem: { tone: StatusTone; label: string } | null
}

const live = (s: ScheduleRow) => s.last_run?.status === 'running' || s.last_run?.status === 'queued'

export function byNextRun(
  rows: AgentIndexRow[],
  schedulesByAgent: ReadonlyMap<string, ScheduleRow[]>,
  now: Date = new Date(),
): { active: ScheduledAgent[]; paused: AgentIndexRow[] } {
  const active: ScheduledAgent[] = []
  const paused: AgentIndexRow[] = []
  for (const agent of rows) {
    const schedules = schedulesByAgent.get(agent.id) ?? []
    if (schedules.length === 0) continue
    const enabled = schedules.filter((s) => s.enabled)
    if (enabled.length === 0) {
      paused.push(agent)
      continue
    }
    const next =
      enabled
        .map((s) => s.next_run_at)
        .filter((at): at is string => Boolean(at))
        .sort()[0] ?? null
    const stuckSince = schedules.find((s) => isStuck(s, now))?.last_run?.started_at ?? null
    active.push({
      agent,
      next,
      running: schedules.some(live),
      stuckSince,
      problem: agentProblem(agent),
    })
  }
  active.sort(
    (x, y) =>
      Number(y.running) - Number(x.running) ||
      (x.next ?? '￿').localeCompare(y.next ?? '￿') ||
      x.agent.name.localeCompare(y.agent.name),
  )
  paused.sort((x, y) => x.name.localeCompare(y.name))
  return { active, paused }
}

export function nextRunSlot(
  item: ScheduledAgent,
  now: Date = new Date(),
): { problem: { tone: StatusTone; label: string } | null; words: string } {
  const { problem } = item
  if (item.stuckSince) return { problem, words: `Running ${elapsed(item.stuckSince, now)}` }
  if (item.running) return { problem, words: 'Running now' }
  return { problem, words: item.next ? whenShort(item.next, now) : '' }
}
