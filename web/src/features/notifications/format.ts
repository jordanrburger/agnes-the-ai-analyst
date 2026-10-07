export function relativeTime(iso: string, now: Date = new Date()): string {
  const then = new Date(iso)
  if (isNaN(then.getTime())) return ''
  const seconds = Math.max(0, Math.round((now.getTime() - then.getTime()) / 1000))
  if (seconds < 60) return 'just now'
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} h ago`
  const days = Math.floor(hours / 24)
  if (days < 7) return days === 1 ? 'yesterday' : `${days} days ago`
  return then.toLocaleDateString('en', { day: 'numeric', month: 'short', year: 'numeric' })
}

export type DayGroup = 'Today' | 'Yesterday' | 'Earlier this week' | 'Earlier'

export const DAY_GROUPS: DayGroup[] = ['Today', 'Yesterday', 'Earlier this week', 'Earlier']

export function dayGroup(iso: string, now: Date = new Date()): DayGroup {
  const then = new Date(iso)
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  const dayMs = 24 * 60 * 60 * 1000
  if (then.getTime() >= startOfToday) return 'Today'
  if (then.getTime() >= startOfToday - dayMs) return 'Yesterday'
  if (then.getTime() >= startOfToday - 6 * dayMs) return 'Earlier this week'
  return 'Earlier'
}
