import type { FeatureNewsEntry, FeatureTheme } from './types'

export type RangePreset =
  | '7d'
  | '14d'
  | '30d'
  | 'month'
  | 'last-month'
  | 'quarter'
  | 'last-quarter'
  | 'all'

export const DEFAULT_RANGE: RangePreset = '30d'

export const RANGE_PRESETS: { id: RangePreset; label: string }[] = [
  { id: '7d', label: 'Last 7 days' },
  { id: '14d', label: 'Last 14 days' },
  { id: '30d', label: 'Last 30 days' },
  { id: 'month', label: 'This month' },
  { id: 'last-month', label: 'Last month' },
  { id: 'quarter', label: 'This quarter' },
  { id: 'last-quarter', label: 'Last quarter' },
  { id: 'all', label: 'All' },
]

export interface DayRange {
  since: string
  until: string
}

export interface TimelineSearch {
  range?: RangePreset
  from?: string
  to?: string
  theme?: string[]
  q?: string
  highlights?: true
  admin?: true
}

const DAY = /^\d{4}-\d{2}-\d{2}$/
const PRESET_IDS = new Set<string>(RANGE_PRESETS.map((p) => p.id))

function pad(value: number): string {
  return String(value).padStart(2, '0')
}

export function isoDay(date: Date): string {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

export function presetRange(preset: RangePreset, today: Date): DayRange {
  const year = today.getFullYear()
  const month = today.getMonth()
  const day = today.getDate()
  const quarterStart = month - (month % 3)
  const upToToday = (since: Date): DayRange => ({ since: isoDay(since), until: isoDay(today) })
  switch (preset) {
    case '7d':
      return upToToday(new Date(year, month, day - 7))
    case '14d':
      return upToToday(new Date(year, month, day - 14))
    case '30d':
      return upToToday(new Date(year, month, day - 30))
    case 'month':
      return upToToday(new Date(year, month, 1))
    case 'last-month':
      return {
        since: isoDay(new Date(year, month - 1, 1)),
        until: isoDay(new Date(year, month, 0)),
      }
    case 'quarter':
      return upToToday(new Date(year, quarterStart, 1))
    case 'last-quarter':
      return {
        since: isoDay(new Date(year, quarterStart - 3, 1)),
        until: isoDay(new Date(year, quarterStart, 0)),
      }
    case 'all':
      return { since: '', until: '' }
  }
}

export function validateTimelineSearch(raw: Record<string, unknown>): TimelineSearch {
  const range = typeof raw.range === 'string' && PRESET_IDS.has(raw.range) ? raw.range : undefined
  const from = typeof raw.from === 'string' && DAY.test(raw.from) ? raw.from : undefined
  const to = typeof raw.to === 'string' && DAY.test(raw.to) ? raw.to : undefined
  const theme = (
    Array.isArray(raw.theme) ? raw.theme : typeof raw.theme === 'string' ? [raw.theme] : []
  ).filter((value): value is string => typeof value === 'string' && value !== '')
  const q = typeof raw.q === 'string' && raw.q !== '' ? raw.q : undefined
  return {
    ...(range && !from && !to && { range: range as RangePreset }),
    ...(from && { from }),
    ...(to && { to }),
    ...(theme.length > 0 && { theme }),
    ...(q && { q }),
    ...(raw.highlights === true || raw.highlights === 'true' ? { highlights: true as const } : {}),
    ...(raw.admin === true || raw.admin === 'true' ? { admin: true as const } : {}),
  }
}

export function isCustomRange(search: TimelineSearch): boolean {
  return search.from !== undefined || search.to !== undefined
}

export function activePreset(search: TimelineSearch): RangePreset | null {
  return isCustomRange(search) ? null : (search.range ?? DEFAULT_RANGE)
}

export function rangeOf(search: TimelineSearch, today: Date): DayRange {
  if (isCustomRange(search)) return { since: search.from ?? '', until: search.to ?? '' }
  return presetRange(search.range ?? DEFAULT_RANGE, today)
}

export function inRange(entry: FeatureNewsEntry, range: DayRange): boolean {
  return (
    (range.since === '' || entry.date >= range.since) &&
    (range.until === '' || entry.date <= range.until)
  )
}

export interface EditionBounds {
  coverage_start: string
  reviewed_through_date: string
}

export function uncoveredEdges(
  range: DayRange,
  edition: EditionBounds,
): { before: boolean; after: boolean } {
  return {
    before: range.since === '' || range.since < edition.coverage_start,
    after: range.until === '' || range.until > edition.reviewed_through_date,
  }
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
const WEEK_MS = 7 * 24 * 60 * 60 * 1000

function weekStart(day: string): number {
  const [year, month, date] = day.split('-').map(Number) as [number, number, number]
  const utc = Date.UTC(year, month - 1, date)
  const weekday = new Date(utc).getUTCDay()
  return utc - ((weekday + 6) % 7) * 24 * 60 * 60 * 1000
}

function weekName(start: number): string {
  const date = new Date(start)
  return `${MONTHS[date.getUTCMonth()]} ${date.getUTCDate()}`
}

export function weeklyCounts(entries: FeatureNewsEntry[]): { week: string; changes: number }[] {
  if (entries.length === 0) return []
  const counts = new Map<number, number>()
  for (const entry of entries) {
    const start = weekStart(entry.date)
    counts.set(start, (counts.get(start) ?? 0) + 1)
  }
  const starts = [...counts.keys()]
  const first = Math.min(...starts)
  const last = Math.max(...starts)
  const weeks: { week: string; changes: number }[] = []
  for (let start = first; start <= last; start += WEEK_MS) {
    weeks.push({ week: weekName(start), changes: counts.get(start) ?? 0 })
  }
  return weeks
}

export interface ThemeGroup {
  theme: FeatureTheme
  major: FeatureNewsEntry[]
  normal: FeatureNewsEntry[]
}

export function groupByTheme(entries: FeatureNewsEntry[], themes: FeatureTheme[]): ThemeGroup[] {
  return themes
    .map((theme) => {
      const own = entries.filter((entry) => entry.theme === theme.id)
      return {
        theme,
        major: own.filter((entry) => entry.importance === 'major'),
        normal: own.filter((entry) => entry.importance !== 'major'),
      }
    })
    .filter((group) => group.major.length + group.normal.length > 0)
}
