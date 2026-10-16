export type StatusTone =
  | 'needs-you'
  | 'failed'
  | 'stuck'
  | 'running'
  | 'found'
  | 'nothing-new'
  | 'ready'
  | 'scheduled'
  | 'stopped'
  | 'paused'
  | 'draft'
  | 'unavailable'

export type StatusColour = 'warning' | 'destructive' | 'info' | 'success' | 'neutral'

export const STATUS_WORDS: Record<StatusTone, string> = {
  'needs-you': 'Needs you',
  failed: 'Failed',
  stuck: 'Running too long',
  running: 'Running',
  found: 'Found something',
  'nothing-new': 'Nothing new',
  ready: 'Ready',
  scheduled: "Hasn't run yet",
  stopped: 'Stopped',
  paused: 'Paused',
  draft: 'Not published yet',
  unavailable: 'Unavailable',
}

export function needsYouWords(count: number): string {
  return count > 1 ? `${count} need you` : STATUS_WORDS['needs-you']
}

export const STATUS_COLOUR: Record<StatusTone, StatusColour> = {
  'needs-you': 'warning',
  stuck: 'warning',
  failed: 'destructive',
  running: 'info',
  found: 'neutral',
  'nothing-new': 'neutral',
  ready: 'success',
  scheduled: 'neutral',
  stopped: 'neutral',
  paused: 'neutral',
  draft: 'neutral',
  unavailable: 'neutral',
}

export const SETTLED_TONES: ReadonlySet<StatusTone> = new Set(['ready', 'scheduled', 'stopped'])

export type ReportKind = 'findings' | 'question' | 'problem' | 'none'

export const RUN_FILTER_WORDS = [
  STATUS_WORDS['needs-you'],
  STATUS_WORDS.failed,
  STATUS_WORDS.found,
  STATUS_WORDS['nothing-new'],
] as const

const RUN: Record<string, { tone: StatusTone; label: string }> = {
  running: { tone: 'running', label: STATUS_WORDS.running },
  queued: { tone: 'running', label: 'Queued' },
  failed: { tone: 'failed', label: STATUS_WORDS.failed },
  error: { tone: 'failed', label: STATUS_WORDS.failed },
  needs_input: { tone: 'needs-you', label: STATUS_WORDS['needs-you'] },
  needs_attention: { tone: 'needs-you', label: STATUS_WORDS['needs-you'] },
  cancelled: { tone: 'stopped', label: STATUS_WORDS.stopped },
}

const FINISHED = new Set(['succeeded', 'completed'])

function outcome(tone: StatusTone): { tone: StatusTone; label: string } {
  return { tone, label: STATUS_WORDS[tone] }
}

export function runStatus(
  status: string,
  reportKind?: ReportKind | null,
): { tone: StatusTone; label: string } {
  const live = RUN[status]
  if (live) return live
  if (!FINISHED.has(status)) return { tone: 'stopped', label: status.replace(/_/g, ' ') }
  if (reportKind === 'problem') return outcome('failed')
  if (reportKind === 'question') return outcome('needs-you')
  if (reportKind === 'none') return outcome('nothing-new')
  return outcome('found')
}

export const isMutedTone = (tone: StatusTone): boolean => tone === 'nothing-new'
