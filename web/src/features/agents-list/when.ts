import { dayAndClock, clock, daysFrom, shortDate, toDate, weekday } from '../../patterns'

const DUE_GRACE_MS = 5 * 60_000

export function sinceDate(iso: string | null | undefined, now: Date = new Date()): string | null {
  const at = toDate(iso)
  return at ? `since ${shortDate(at, now)}` : null
}

export function elapsed(iso: string, now: Date = new Date()): string {
  const min = Math.max(1, Math.round((now.getTime() - Date.parse(iso)) / 60_000))
  return min < 60 ? `${min}\u00a0min` : `${Math.round(min / 60)}\u00a0h`
}

export function dueLabel(at: Date, now: Date, running = false): string | null {
  if (at.getTime() > now.getTime()) return null
  if (running) return 'After this run'
  return now.getTime() - at.getTime() <= DUE_GRACE_MS ? 'Due now' : `Late · ${dayAndClock(at, now)}`
}

export function whenShort(
  iso: string | null | undefined,
  now: Date = new Date(),
  running = false,
): string {
  const at = toDate(iso)
  if (!at) return ''
  const due = dueLabel(at, now, running)
  if (due) return due
  const days = daysFrom(at, now)
  if (days === 0) return `Today ${clock(at)}`
  if (days === 1) return `Tomorrow ${clock(at)}`
  if (days < 7) return `${weekday(at)} ${clock(at)}`
  return shortDate(at, now)
}

export function nextRunWords(iso: string, now: Date = new Date()): string {
  const at = toDate(iso)
  const due = at ? dueLabel(at, now) : null
  if (at && due)
    return due.startsWith('Late')
      ? `Late, it was due ${dayAndClock(at, now).replace(/^Yesterday/, 'yesterday')}`
      : due
  const when = whenShort(iso, now)
  if (!when) return ''
  return `Next run ${when.replace(/^(Today|Tomorrow)/, (w) => w.toLowerCase())}`
}
