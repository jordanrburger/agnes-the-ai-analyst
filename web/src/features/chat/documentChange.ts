import { formatAbsolute, parseTimestamp } from '../../patterns/timeFormat'

const dayNumber = (date: Date) =>
  Math.floor(Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()) / (24 * 60 * 60 * 1000))

export const changedWhen = (value: string, now: Date = new Date()) => {
  const date = parseTimestamp(value)
  if (!date) return ''
  const days = dayNumber(now) - dayNumber(date)
  if (days === 0) return 'today'
  if (days === 1) return 'yesterday'
  return formatAbsolute(value, { dateOnly: true })
}
