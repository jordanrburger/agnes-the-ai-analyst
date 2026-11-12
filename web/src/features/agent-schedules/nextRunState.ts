export type NextRunState = 'upcoming' | 'due' | 'late'

const DUE_GRACE_MS = 5 * 60_000

export function nextRunState(iso: string, now: Date = new Date()): NextRunState {
  const overdue = now.getTime() - Date.parse(iso)
  if (overdue > DUE_GRACE_MS) return 'late'
  if (overdue >= 0) return 'due'
  return 'upcoming'
}
