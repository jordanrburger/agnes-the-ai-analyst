import { parseTimestamp } from '../../patterns'

const DAY_MS = 86_400_000

export function ageInDays(value: string | null | undefined, now: number): number | null {
  const date = parseTimestamp(value)
  return date ? Math.floor((now - date.getTime()) / DAY_MS) : null
}

export function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`
}

export function foldAccents(value: string): string {
  return value
    .normalize('NFD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
}
