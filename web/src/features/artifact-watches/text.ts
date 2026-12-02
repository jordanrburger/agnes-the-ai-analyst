import { formatTimestamp } from '../../patterns'
import type { WatchChannel } from '../artifacts-filters/watchChannelApi'
import type { DeliveryTestResult } from './api'
import { STATUS_EVENTS } from '../artifact-detail/settings'

const EVENT_LABELS: Record<string, string> = {
  version: 'New version',
  comment: 'Comment',
  read: 'Read',
  expiry: 'Expiry',
  final: 'Marked as final',
}

const RUN_LABELS: Record<string, string> = {
  queued: 'waiting to run',
  running: 'running',
  succeeded: 'answered',
  failed: 'failed',
  needs_input: 'needs your input',
  cancelled: 'cancelled',
  expired: 'expired',
}

const FAILED_RUNS = new Set(['failed', 'expired', 'cancelled'])

export const CHAT_OFF =
  'Your agent cannot run here: chat is turned off on this instance, so changes are not delivered. Ask an admin to turn chat on.'

export interface Line {
  text: string
  failed: boolean
}

export interface RunLine extends Line {
  sessionId: string | null
}

interface Delivery {
  last_status?: string | null
  last_error?: string | null
  last_delivery_at?: string | null
  last_event_at?: string | null
}

export function eventList(events: readonly string[] | null | undefined, statusOn = true): string {
  return (events ?? [])
    .filter((e) => statusOn || !STATUS_EVENTS.has(e))
    .map((e) => EVENT_LABELS[e] ?? e)
    .join(', ')
}

export function deliveryLine(row: Delivery): Line {
  if (!row.last_status) return { text: 'Nothing delivered yet', failed: false }
  const when = row.last_delivery_at || row.last_event_at
  const text = `Last: ${row.last_status}${when ? ` · ${formatTimestamp(when)}` : ''}${
    row.last_error ? ` — ${row.last_error}` : ''
  }`
  return { text, failed: row.last_status === 'failed' }
}

export function runLine(channel: WatchChannel, agentsAvailable: boolean): RunLine | null {
  if (channel.target_kind !== 'agent') return null
  if (!agentsAvailable) return { text: CHAT_OFF, failed: true, sessionId: null }
  const run = channel.last_run
  if (!run) return null
  const status = run.status ?? ''
  const when = run.finished_at || run.started_at
  const failed = FAILED_RUNS.has(status)
  const text = `Last run: ${RUN_LABELS[status] ?? status}${when ? ` · ${formatTimestamp(when)}` : ''}${
    failed && run.error_message ? ` — ${run.error_message}` : ''
  }`
  return { text, failed, sessionId: run.session_id ?? null }
}

export function testResultLine(out: DeliveryTestResult): Line {
  if (!out.ok) return { text: `Test failed — ${out.error || 'no answer'}`, failed: true }
  if (out.job_id)
    return {
      text: 'Your agent is running — its last run below links its answer once it finishes.',
      failed: false,
    }
  return {
    text: `Delivered — HTTP ${out.status_code} in ${out.duration_ms} ms`,
    failed: false,
  }
}
