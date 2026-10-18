import type { AgentSchedulesApi } from './api'
import type { AgentRun, ScheduleRow } from './types'

export interface ScheduleRunHistory {
  older: AgentRun[]
  recent: AgentRun[]
}

export async function loadScheduleRuns(
  client: Pick<AgentSchedulesApi, 'listRuns' | 'getRun'>,
  schedule: ScheduleRow,
): Promise<ScheduleRunHistory> {
  const slug = schedule.agent_slug
  if (!slug) return { older: [], recent: [] }
  const page = await client.listRuns(slug, schedule.id)
  const shown = new Set(page.data.map((r) => r.id))
  const missing = schedule.attention_run_ids.filter((id) => !shown.has(id))
  const older = await Promise.all(missing.map((id) => client.getRun(slug, id).catch(() => null)))
  return {
    older: older.filter((r): r is AgentRun => r !== null),
    recent: page.data,
  }
}

export const TERMINAL_RUN_STATUSES = new Set([
  'succeeded',
  'failed',
  'needs_attention',
  'needs_input',
  'cancelled',
  'expired',
])

export interface FollowRunOptions {
  firstDelayMs: number
  delayMs: number
  maxTries: number
  isCancelled: () => boolean
}

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms))

export async function followRun<R extends { status: string }>(
  fetchRun: () => Promise<R>,
  { firstDelayMs, delayMs, maxTries, isCancelled }: FollowRunOptions,
): Promise<R | null> {
  for (let tries = 0; tries < maxTries; tries += 1) {
    await sleep(tries === 0 ? firstDelayMs : delayMs)
    if (isCancelled()) return null
    const run = await fetchRun().catch(() => null)
    if (run && TERMINAL_RUN_STATUSES.has(run.status)) return run
  }
  return null
}

export function runOutcomeMessage(
  name: string,
  run: { status: string; error_message?: string | null },
): { text: string; kind: 'success' | 'error' } {
  if (run.status === 'succeeded') return { text: `${name} succeeded.`, kind: 'success' }
  const status = run.status.replace(/_/g, ' ')
  return {
    text: `${name} ${status}${run.error_message ? ': ' + run.error_message : '.'}`,
    kind: 'error',
  }
}
