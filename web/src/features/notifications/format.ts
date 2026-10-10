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

export function shortTime(iso: string, now: Date = new Date()): string {
  const then = new Date(iso)
  if (isNaN(then.getTime())) return ''
  const minutes = Math.max(0, Math.floor((now.getTime() - then.getTime()) / 60_000))
  if (minutes < 1) return 'now'
  if (minutes < 60) return `${minutes}m`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours}h`
  const days = Math.floor(hours / 24)
  if (days < 7) return `${days}d`
  const sameYear = then.getFullYear() === now.getFullYear()
  return then.toLocaleDateString(
    'en',
    sameYear ? { day: 'numeric', month: 'short' } : { month: 'short', year: 'numeric' },
  )
}

export const COUNT_CAP = 99

export function cappedCount(count: number): string {
  return count > COUNT_CAP ? `${COUNT_CAP}+` : String(count)
}

export function itemsLabel(count: number, hasMore: boolean): string {
  if (count > COUNT_CAP) return `${COUNT_CAP}+ items`
  if (hasMore) return `${count}+ items`
  return `${count} ${count === 1 ? 'item' : 'items'}`
}

export type DayGroup = 'Today' | 'Yesterday' | 'This week' | 'Last week' | 'Earlier'

export const DAY_GROUPS: DayGroup[] = ['Today', 'Yesterday', 'This week', 'Last week', 'Earlier']

export function activityAt(item: { created_at: string; resolved_at?: string | null }): string {
  return item.resolved_at ?? item.created_at
}

export function dayGroup(iso: string, now: Date = new Date()): DayGroup {
  const then = new Date(iso).getTime()
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const yesterday = new Date(today)
  yesterday.setDate(today.getDate() - 1)
  const monday = new Date(today)
  monday.setDate(today.getDate() - ((today.getDay() + 6) % 7))
  const lastMonday = new Date(monday)
  lastMonday.setDate(monday.getDate() - 7)
  if (then >= today.getTime()) return 'Today'
  if (then >= yesterday.getTime()) return 'Yesterday'
  if (then >= monday.getTime()) return 'This week'
  if (then >= lastMonday.getTime()) return 'Last week'
  return 'Earlier'
}
