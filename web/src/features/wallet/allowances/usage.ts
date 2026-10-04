const SCALE = 6
const DECIMAL = /^(\d+)(?:\.(\d{1,6}))?$/

export type Headroom = { kind: 'unknown' } | { kind: 'none' } | { kind: 'left'; usd: string }

function toUnits(usd: string): bigint | null {
  const match = DECIMAL.exec(usd.trim())
  if (!match) return null
  return BigInt(match[1] + (match[2] ?? '').padEnd(SCALE, '0'))
}

function fromUnits(units: bigint): string {
  const digits = units.toString().padStart(SCALE + 1, '0')
  const whole = digits.slice(0, -SCALE)
  const fraction = digits.slice(-SCALE).replace(/0+$/, '').padEnd(2, '0')
  return `${whole}.${fraction}`
}

export function headroom(limit: string, used: string, pending: string): Headroom {
  const l = toUnits(limit)
  const u = toUnits(used)
  const p = toUnits(pending)
  if (l === null || u === null || p === null) return { kind: 'unknown' }
  const left = l - u - p
  return left > 0n ? { kind: 'left', usd: fromUnits(left) } : { kind: 'none' }
}

export type Level = 'ok' | 'eighty' | 'full' | 'over' | 'unknown'

export interface Utilisation {
  level: Level
  percent: number
  committed: bigint
  limit: bigint
}

export function utilisation(limit: string, used: string, pending: string): Utilisation {
  const l = toUnits(limit)
  const u = toUnits(used)
  const p = toUnits(pending)
  if (l === null || u === null || p === null) {
    return { level: 'unknown', percent: 0, committed: 0n, limit: 0n }
  }
  const committed = u + p
  if (l === 0n) {
    return { level: committed > 0n ? 'over' : 'full', percent: 100, committed, limit: l }
  }
  const percent = Number((committed * 100n) / l)
  const level: Level =
    committed > l ? 'over' : committed === l ? 'full' : committed * 5n >= l * 4n ? 'eighty' : 'ok'
  return { level, percent, committed, limit: l }
}

export function compareUtilisation(a: Utilisation, b: Utilisation): number {
  if (a.level === 'unknown' || b.level === 'unknown') {
    return a.level === b.level ? 0 : a.level === 'unknown' ? 1 : -1
  }
  if (a.limit === 0n || b.limit === 0n) {
    if (a.limit !== 0n) return 1
    if (b.limit !== 0n) return -1
    return a.committed === b.committed ? 0 : a.committed > b.committed ? -1 : 1
  }
  const left = a.committed * b.limit
  const right = b.committed * a.limit
  return left === right ? 0 : left > right ? -1 : 1
}

export interface AllowanceUsageInput {
  daily_usd: string
  monthly_usd: string
  used_today_usd: string
  pending_today_usd: string
  used_month_usd: string
  pending_month_usd: string
}

export function peakUtilisation(a: AllowanceUsageInput): Utilisation {
  const day = utilisation(a.daily_usd, a.used_today_usd, a.pending_today_usd)
  const month = utilisation(a.monthly_usd, a.used_month_usd, a.pending_month_usd)
  return compareUtilisation(day, month) <= 0 ? day : month
}
