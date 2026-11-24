export interface WeekRhythm {
  days: ReadonlySet<number>
  time: string
}

const number = (part: string, max: number): number | null => {
  if (!/^\d+$/.test(part)) return null
  const value = Number(part)
  return value <= max ? value : null
}

const ALL_WEEK: ReadonlySet<number> = new Set([0, 1, 2, 3, 4, 5, 6])

const mondayFirst = (cronDay: number): number => (cronDay + 6) % 7

const weekdays = (field: string): Set<number> | null => {
  if (field === '*') return new Set(ALL_WEEK)
  const days = new Set<number>()
  for (const piece of field.split(',')) {
    const [from, to] = piece.split('-')
    const start = number(from ?? '', 7)
    const end = to === undefined ? start : number(to, 7)
    if (start === null || end === null || end < start) return null
    for (let day = start; day <= end; day += 1) days.add(mondayFirst(day % 7))
  }
  return days
}

const clock = (text: string): string | null => {
  const match = /^(\d{1,2}):(\d{2})$/.exec(text.trim())
  if (!match) return null
  const h = number(match[1] ?? '', 23)
  const m = number(match[2] ?? '', 59)
  return h === null || m === null ? null : `${h}:${String(m).padStart(2, '0')}`
}

export function weekRhythm(schedule: string): WeekRhythm | null {
  const raw = schedule.trim()
  const daily = /^daily\s+([\d:,\s]+)$/.exec(raw)
  if (daily) {
    const times = (daily[1] ?? '').split(',').map(clock)
    if (times.length === 0 || times.some((t) => t === null)) return null
    return { days: ALL_WEEK, time: times.join(', ') }
  }
  const fields = raw.replace(/^cron\s+/, '').split(/\s+/)
  if (fields.length !== 5) return null
  const [minute, hour, dom, month, dow] = fields as [string, string, string, string, string]
  const m = number(minute, 59)
  const h = number(hour, 23)
  if (m === null || h === null || dom !== '*' || month !== '*') return null
  const days = weekdays(dow)
  if (!days) return null
  return { days, time: `${h}:${String(m).padStart(2, '0')}` }
}
