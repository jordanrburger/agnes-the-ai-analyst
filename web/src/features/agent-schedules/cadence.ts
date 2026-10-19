import { clock } from '../../patterns'
const TIMES = /((?:\d{2}:\d{2})(?:(?:, | and )\d{2}:\d{2})*) UTC/

function instant(hhmm: string, on: Date | null): Date {
  const [h, m] = hhmm.split(':').map(Number)
  const day = on && !Number.isNaN(on.getTime()) ? on : new Date()
  return new Date(Date.UTC(day.getUTCFullYear(), day.getUTCMonth(), day.getUTCDate(), h!, m!))
}

function local(hhmm: string, on: Date | null): string {
  const at = instant(hhmm, on)
  let text = clock(at)
  let shift = at.getDate() - at.getUTCDate()
  if (shift > 1) shift = -1
  if (shift < -1) shift = 1
  if (shift === 1) text += ' next day'
  if (shift === -1) text += ' previous day'
  return text
}

const and = (parts: string[]) =>
  parts.length === 1 ? parts[0]! : `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`

export function cadenceWords(
  label: string | null | undefined,
  raw: string,
  nextRunIso?: string | null,
  timezone?: string | null,
): string {
  const words = (label ?? '').trim()
  if (!words || words === raw.trim() || words === raw.replace(/^cron /, '').trim())
    return timezone ? `Custom schedule (${timezone})` : 'Custom schedule'
  if (timezone) return words
  const m = TIMES.exec(words)
  if (!m) return words
  const on = nextRunIso ? new Date(nextRunIso) : null
  const times = m[1]!.match(/\d{2}:\d{2}/g) ?? []
  if (times.length === 0 || times.every((t) => instant(t, on).getTimezoneOffset() === 0))
    return words
  return words.replace(m[0], and(times.map((t) => local(t, on))))
}
