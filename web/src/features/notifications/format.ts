import { pluralize } from '../../patterns/pluralize'
export const COUNT_CAP = 99

export function cappedCount(count: number): string {
  return count > COUNT_CAP ? `${COUNT_CAP}+` : String(count)
}

export function itemsLabel(count: number, hasMore: boolean): string {
  if (count > COUNT_CAP) return `${COUNT_CAP}+ items`
  if (hasMore) return `${count}+ items`
  return pluralize(count, 'item')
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
