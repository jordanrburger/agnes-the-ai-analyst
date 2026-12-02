import { dayAndClock, sinceWord } from '../../patterns'
import type { ResourceChipProps } from '../../patterns'
import { STATUS_WORDS } from '../../patterns/statusWords'
import { STUCK_AFTER_MS } from '../agent-schedules/attention'
import { pluralize } from '../../patterns/pluralize'

export interface RunCardFile {
  name: string
  url: string
  kind: string
}

const FILE_KINDS: [string, string[]][] = [
  ['table', ['.csv', '.tsv', '.xlsx', '.xls', '.parquet']],
  ['pdf', ['.pdf']],
  ['image', ['.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg']],
  ['page', ['.html', '.htm']],
  ['document', ['.md', '.txt', '.docx', '.doc', '.pptx']],
]

export function fileKind(name: string): string {
  const dot = name.lastIndexOf('.')
  const suffix = dot >= 0 ? name.slice(dot).toLowerCase() : ''
  return FILE_KINDS.find(([, suffixes]) => suffixes.includes(suffix))?.[0] ?? 'file'
}

export function chipLook(kind: string): Pick<ResourceChipProps, 'kind' | 'glyph'> {
  if (kind === 'table') return { kind: 'table' }
  if (kind === 'image' || kind === 'file') return { kind: 'data', glyph: 'fallback' }
  return { kind: 'data', glyph: 'doc' }
}

export interface RunCardFix {
  label: string
  href?: string | null
  reason?: string | null
}

export interface RunCardItem {
  run_id: string
  status?: string | null
  live?: boolean
  schedule_id?: string | null
  schedule_name?: string | null
  headline?: string | null
  summary?: string | null
  body?: string | null
  moment?: string | null
  finished_at?: string | null
  started_at?: string | null
  run_now?: boolean
  can_cancel?: boolean
  cancel_requested?: boolean
  files?: RunCardFile[]
  error?: { code?: string | null; text?: string | null; fix?: RunCardFix | null } | null
  background_updates?: {
    update_id: string
    run_id: string
    state: 'requested' | 'delivered' | 'rejected' | 'unconfirmed'
    phase: 'queued' | 'initial' | 'running'
    reason?: string | null
    child_turn_id?: string | null
  }[]
}

export type RunCardType =
  | 'findings'
  | 'finished'
  | 'question'
  | 'failed'
  | 'fixed'
  | 'stopped'
  | 'waiting'
  | 'quiet'
  | 'live'

export interface RunCardData {
  type: RunCardType
  items: RunCardItem[]
  expanded: boolean
  working: boolean
  busy?: boolean
  stopping?: boolean
  live: boolean
  admin?: boolean
  covered?: boolean
  now: number
}

export interface RunCardHandlers {
  onAsk: (item: RunCardItem) => void
  onDetails: (runId: string) => void
  onRunAgain: (item: RunCardItem) => void
  onStop: (item: RunCardItem) => void
  onToggle: () => void
}

export const momentOf = (item: RunCardItem) =>
  item.moment || item.finished_at || item.started_at || null

export function whenText(item: RunCardItem, now: number): string {
  return dayAndClock(momentOf(item), new Date(now))
}

export function sourceText(item: RunCardItem, now: number): string {
  return [
    item.schedule_id ? (item.run_now ? 'Manual run' : 'Scheduled run') : 'Run',
    item.schedule_name,
    whenText(item, now),
  ]
    .filter(Boolean)
    .join(' · ')
}

function joinNatural(parts: string[]): string {
  if (parts.length <= 1) return parts.join('')
  return `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`
}

export function quietText(items: RunCardItem[], now: number): string {
  const days: string[] = []
  for (const item of items) {
    const day = sinceWord(momentOf(item), new Date(now))
    if (!days.includes(day)) days.push(day)
  }
  const on = days.every((d) => d === 'today' || d === 'yesterday') ? '' : 'on '
  const count = items.length
  return `${STATUS_WORDS['nothing-new']} · ${pluralize(count, 'check')} ${on}${joinNatural(days)}`
}

export function failedWord(items: RunCardItem[], now: number): string {
  if (items.length < 2) return STATUS_WORDS.failed
  const first = sinceWord(momentOf(items[0]!), new Date(now))
  return `${STATUS_WORDS.failed} ${items.length} times in a row, since ${first}`
}

export function liveStuck(item: RunCardItem, now: number): boolean {
  if (item.status === 'queued') return false
  const started = item.started_at ? Date.parse(item.started_at) : NaN
  return !Number.isNaN(started) && now - started > STUCK_AFTER_MS
}

export const asksApproval = (item: RunCardItem) => item.status === 'needs_attention'
