import type { components } from '../../api/schema'
import type { RunCardItem, RunCardType } from '../agent-conversation/runCardModel'
import type { ChatMessage, TranscriptItem } from './model'
import { TASK_WAITING_END } from '../../patterns/statusWords'

export type RunRow = components['schemas']['RunCard']

export const RUN_POLL_MS = 20_000
export const RUN_WORKING_POLL_MS = 5_000
export const RUN_WORKING_GIVE_UP_MS = 15 * 60 * 1000
export const RUN_STUCK_AFTER_MS = 60 * 60 * 1000
export const RUN_PENDING_GIVE_UP_MS = 20_000
export const RUN_PULSE_MS = 2_000

export interface RunEntry {
  key: string
  type: RunCardType
  items: RunRow[]
  runIds: string[]
  moment: number
}

export const momentMs = (item: RunCardItem): number => {
  const parsed = Date.parse(item.moment || item.finished_at || item.started_at || '')
  return Number.isNaN(parsed) ? 0 : parsed
}

const sameError = (a: RunRow, b: RunRow): boolean =>
  !!a.schedule_id &&
  a.schedule_id === b.schedule_id &&
  (a.error?.code ?? '') === (b.error?.code ?? '') &&
  (a.error?.text ?? '') === (b.error?.text ?? '')

export const entryType = (item: RunRow): RunCardType => {
  if (item.live) return 'live'
  if (item.status === 'cancelled') return 'stopped'
  if (item.status === 'succeeded' && item.end_reason === TASK_WAITING_END) return 'waiting'
  if (item.status === 'failed' && item.superseded_by_run_id) return 'fixed'
  if (!item.report_kind && item.status === 'succeeded') return 'finished'
  if (item.report_kind === 'none' || !item.report_kind) {
    return item.status === 'failed' ? 'failed' : 'quiet'
  }
  if (item.status === 'failed' || (item.report_kind === 'problem' && item.status !== 'succeeded')) {
    return 'failed'
  }
  if (item.report_kind === 'question') return 'question'
  return item.report_kind === 'findings' ? 'findings' : 'quiet'
}

export const postedRunId = (message: ChatMessage): string | undefined =>
  message.role === 'assistant' && message.persistedId && !message.streaming
    ? message.producerRunId
    : undefined

export const groupRuns = (
  items: readonly RunRow[],
  transcript: readonly TranscriptItem[] = [],
): RunEntry[] => {
  const posted = new Set(
    transcript.flatMap((item) => {
      const runId = item.kind === 'message' ? postedRunId(item.message) : undefined
      return runId ? [runId] : []
    }),
  )
  const visible = items.filter((item) => item.status !== 'succeeded' || !posted.has(item.run_id))
  const groups: { type: RunCardType; items: RunRow[] }[] = []
  const ordered = visible.filter((i) => !i.live).sort((a, b) => momentMs(a) - momentMs(b))
  for (const item of ordered) {
    const type = entryType(item)
    const last = groups[groups.length - 1]
    const tail = last?.items[last.items.length - 1]
    if (last && type === 'quiet' && last.type === 'quiet') last.items.push(item)
    else if (last && tail && type === 'failed' && last.type === 'failed' && sameError(tail, item)) {
      last.items.push(item)
    } else groups.push({ type, items: [item] })
  }
  for (const item of visible) if (item.live) groups.push({ type: 'live', items: [item] })
  return groups.flatMap(({ type, items: grouped }) => {
    const first = grouped[0]
    const last = grouped[grouped.length - 1]
    if (!first || !last) return []
    return [
      {
        key: first.run_id,
        type,
        items: grouped,
        runIds: grouped.map((i) => i.run_id),
        moment: momentMs(last),
      },
    ]
  })
}

export const isStuck = (item: RunCardItem, now: number): boolean => {
  const started = Date.parse(item.started_at ?? '')
  return !Number.isNaN(started) && now - started > RUN_STUCK_AFTER_MS
}

export const replyHeadline = (item: RunCardItem): string =>
  item.headline || item.schedule_name || 'this run'

export const END = 'end'

const CURRENT_ORDER: Partial<Record<RunCardType, number>> = { waiting: 1, live: 2 }

const currentRank = (entry: RunEntry): number => CURRENT_ORDER[entry.type] ?? 0

export const placeRuns = (
  entries: readonly RunEntry[],
  items: readonly TranscriptItem[],
): Map<number | typeof END, RunEntry[]> => {
  const placed = new Map<number | typeof END, RunEntry[]>()
  const sorted = [...entries].sort(
    (a, b) => currentRank(a) - currentRank(b) || a.moment - b.moment,
  )
  const stamps: number[] = []
  let carried = -Infinity
  for (const item of items) {
    const parsed = item.kind === 'message' ? Date.parse(item.message.createdAt ?? '') : NaN
    if (!Number.isNaN(parsed)) carried = parsed
    stamps.push(carried)
  }
  for (const entry of sorted) {
    const at = currentRank(entry) > 0 ? -1 : stamps.findIndex((stamp) => stamp > entry.moment)
    const slot = at === -1 ? END : at
    placed.set(slot, [...(placed.get(slot) ?? []), entry])
  }
  return placed
}

export const entryHolding = (entries: readonly RunEntry[], runId: string): RunEntry | undefined =>
  entries.find((entry) => entry.runIds.includes(runId))
