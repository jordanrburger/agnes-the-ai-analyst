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
  | 'unpublished'
  | 'unavailable'
  | 'waiting'

export type StatusColor = 'warning' | 'destructive' | 'info' | 'success' | 'neutral'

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
  draft: 'Draft',
  unpublished: 'Unpublished changes',
  unavailable: 'Unavailable',
  waiting: 'Waiting',
}

export const NEEDS_OWNER_WORD = 'Needs owner'

export const FINISHED_WORD = 'Finished'

export const DONE_WORD = 'Done'

export function needsYouWords(count: number): string {
  return count > 1 ? `${count} need you` : STATUS_WORDS['needs-you']
}

export const STATUS_COLOR: Record<StatusTone, StatusColor> = {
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
  unpublished: 'neutral',
  unavailable: 'neutral',
  waiting: 'info',
}

export const SETTLED_TONES: ReadonlySet<StatusTone> = new Set(['ready', 'scheduled', 'stopped'])

export type ReportKind = 'findings' | 'question' | 'problem' | 'none'

export const RUN_FILTER_WORDS = [
  STATUS_WORDS['needs-you'],
  STATUS_WORDS.failed,
  STATUS_WORDS.waiting,
  STATUS_WORDS.found,
  STATUS_WORDS['nothing-new'],
] as const

const FAILED = new Set(['failed', 'error'])
const ASKING = new Set(['needs_input', 'needs_attention', 'expired'])
const FINISHED = new Set(['succeeded', 'completed'])

function outcome(tone: StatusTone, label: string = STATUS_WORDS[tone]) {
  return { tone, label }
}

export const TASK_WAITING_END = 'task_waiting'
export const TASK_WAITED_END = 'task_waited'

export function runStatus(
  status: string,
  reportKind?: ReportKind | null,
  endReason?: string | null,
): { tone: StatusTone; label: string } {
  if (status === 'running') return outcome('running')
  if (status === 'queued') return outcome('running', 'Queued')
  if (status === 'cancelled') return outcome('stopped')
  if (FINISHED.has(status) && endReason === TASK_WAITING_END) return outcome('waiting')
  if (FINISHED.has(status) && endReason === TASK_WAITED_END) return outcome('paused')
  if (FAILED.has(status) || reportKind === 'problem') return outcome('failed')
  if (ASKING.has(status) || reportKind === 'question') return outcome('needs-you')
  if (reportKind === 'none') return outcome('nothing-new')
  if (FINISHED.has(status) && reportKind === null) return outcome('found', FINISHED_WORD)
  if (FINISHED.has(status) || reportKind === 'findings') return outcome('found')
  return outcome('stopped', status.replace(/_/g, ' '))
}

export const isMutedTone = (tone: StatusTone): boolean => tone === 'nothing-new'

export type SignInState = 'connected' | 'needed' | 'expired'

export const SIGN_IN_WORDS: Record<SignInState, string> = {
  connected: 'Connected',
  needed: 'Sign in needed',
  expired: 'Sign-in expired',
}

export function signInStatus(state: SignInState): {
  label: string
  color: 'green-inverse' | 'amber-inverse'
} {
  return {
    label: SIGN_IN_WORDS[state],
    color: state === 'connected' ? 'green-inverse' : 'amber-inverse',
  }
}

export const sentenceWord = (word: string): string => {
  const text = word.replace(/_/g, ' ').trim()
  return text.charAt(0).toUpperCase() + text.slice(1)
}
