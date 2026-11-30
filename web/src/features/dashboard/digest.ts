import type { components } from '../../api/schema'
import { keepAcronyms } from '../../patterns'
import {
  STATUS_WORDS,
  TASK_WAITED_END,
  TASK_WAITING_END,
  type StatusTone,
} from '../../patterns/statusWords'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentIndexRow } from '../agents-list/model'
import { humanRunMessage } from './model'
import { asksOwner, fixFrom, scheduleFix, type AgentFix } from '../agent-fixes/model'

export type RecentRun = components['schemas']['AgentRunOut']
export type RecentRuns = components['schemas']['AgentRunRecentOut']

export type DigestBucket = 'waiting' | 'failed' | 'running' | 'held' | 'finished'

export interface DigestLine {
  key: string
  run: RecentRun
  agent: AgentIndexRow | undefined
  name: string
  bucket: DigestBucket
  tone: StatusTone
  detail: string
  href: string
  fix: AgentFix | null
}

export interface Digest {
  counts: Record<DigestBucket, number>
  lines: DigestLine[]
}

export const DIGEST_LABELS: Record<DigestBucket, string> = {
  finished: 'finished',
  failed: 'failed',
  running: 'running',
  held: 'waiting',
  waiting: 'waiting on you',
}

export const DIGEST_TONES: Record<DigestBucket, StatusTone | undefined> = {
  finished: undefined,
  failed: 'failed',
  running: 'running',
  held: 'waiting',
  waiting: 'needs-you',
}

const BUCKET_TONE: Record<DigestBucket, StatusTone> = {
  finished: 'ready',
  failed: 'failed',
  running: 'running',
  held: 'waiting',
  waiting: 'needs-you',
}

const ORDER: DigestBucket[] = ['waiting', 'failed', 'running', 'held', 'finished']

export function bucketOf(status: string, endReason?: string | null): DigestBucket | null {
  if (status === 'succeeded' && endReason === TASK_WAITED_END) return null
  if (status === 'succeeded') return endReason === TASK_WAITING_END ? 'held' : 'finished'
  if (status === 'failed' || status === 'expired') return 'failed'
  if (status === 'queued' || status === 'running') return 'running'
  if (status === 'needs_input' || status === 'needs_attention') return 'waiting'
  return null
}

export function dayStart(now: Date): Date {
  return new Date(now.getFullYear(), now.getMonth(), now.getDate())
}

const firstLine = (text: string | null | undefined) =>
  (text ?? '').trim().split('\n')[0]?.trim() ?? ''

function detailOf(run: RecentRun, bucket: DigestBucket): string {
  if (bucket === 'running') return run.status === 'queued' ? 'Starting' : 'Running'
  if (bucket === 'held') return firstLine(run.headline) || 'Waiting'
  if (bucket === 'waiting')
    return firstLine(run.attention_reason) || firstLine(run.headline) || 'Needs you'
  if (bucket === 'failed') {
    const message = firstLine(run.error_message)
    return (
      (message && humanRunMessage(run.error_code, message)) || firstLine(run.headline) || 'Failed'
    )
  }
  return firstLine(run.headline) || 'Finished'
}

function runFix(
  run: RecentRun,
  agent: AgentIndexRow | undefined,
  schedules: Map<string, ScheduleRow>,
): AgentFix | null {
  if (!run.needs_attention) return null
  const schedule =
    run.trigger_kind === 'schedule' && run.trigger_ref ? schedules.get(run.trigger_ref) : undefined
  if (schedule && asksOwner(schedule)) return scheduleFix(schedule)
  return fixFrom(
    { fix: run.fix, errorCode: run.error_code, status: run.status },
    {
      agentId: run.agent_id,
      agentName: agent?.name,
      slug: agent?.slug ?? schedule?.agent_slug ?? undefined,
      scheduleId: schedule?.id,
      runId: run.id,
    },
    schedule?.connection_issues ?? [],
  )
}

export function runHref(run: Pick<RecentRun, 'agent_id' | 'id'>): string {
  return `/agents?open=${encodeURIComponent(run.agent_id)}&run=${encodeURIComponent(run.id)}`
}

export function runTarget(
  run: Pick<RecentRun, 'agent_id' | 'id' | 'url'>,
  agent: Pick<AgentIndexRow, 'is_default'> | undefined,
  defaultOpensHere: boolean,
): string {
  if (agent?.is_default && !defaultOpensHere && run.url) return run.url
  return runHref(run)
}

export function buildDigest(
  runs: RecentRun[],
  agents: AgentIndexRow[] | null | undefined,
  schedules: ScheduleRow[] | null | undefined,
  defaultOpensHere = true,
  every = false,
): Digest {
  const byAgent = new Map((agents ?? []).map((agent) => [agent.id, agent]))
  const bySchedule = new Map((schedules ?? []).map((schedule) => [schedule.id, schedule]))
  const counts: Record<DigestBucket, number> = {
    waiting: 0,
    failed: 0,
    running: 0,
    held: 0,
    finished: 0,
  }
  const lines: DigestLine[] = []
  for (const run of runs) {
    const bucket = bucketOf(run.status, run.end_reason)
    if (!bucket) continue
    counts[bucket] += 1
    const agent = byAgent.get(run.agent_id)
    const stuck = bucket === 'running' && run.status === 'running' && Boolean(agent?.stuck)
    lines.push({
      key: run.id,
      run,
      agent,
      name: keepAcronyms(agent?.name ?? 'An agent'),
      bucket,
      tone: stuck ? 'stuck' : BUCKET_TONE[bucket],
      detail: stuck ? STATUS_WORDS.stuck : detailOf(run, bucket),
      href: runTarget(run, agent, defaultOpensHere),
      fix: runFix(run, agent, bySchedule),
    })
  }
  const time = (line: DigestLine) =>
    Date.parse(line.run.finished_at ?? line.run.started_at ?? '') || 0
  const rank = (line: DigestLine) => (line.run.needs_attention ? 0 : ORDER.indexOf(line.bucket) + 1)
  const sorted = [...lines].sort((a, b) => time(b) - time(a))
  const newest = every ? sorted : latestPerCause(sorted)
  newest.sort((a, b) => rank(a) - rank(b) || time(b) - time(a))
  counts.held = newest.filter((line) => line.bucket === 'held').length
  return { counts, lines: newest }
}

function latestPerCause(lines: DigestLine[]): DigestLine[] {
  const seen = new Set<string>()
  return lines.filter((line) => {
    const key = `${line.run.agent_id}:${line.run.trigger_ref ?? line.run.id}`
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}
