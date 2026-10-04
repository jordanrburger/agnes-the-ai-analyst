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
