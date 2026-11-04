export interface NumberOptions {
  digits?: number
  fixed?: boolean
  compact?: boolean
}

const formats = new Map<string, Intl.NumberFormat>()

function format(options: Intl.NumberFormatOptions): Intl.NumberFormat {
  const key = JSON.stringify(options)
  let found = formats.get(key)
  if (!found) {
    found = new Intl.NumberFormat(undefined, options)
    formats.set(key, found)
  }
  return found
}

function digitsOf({ digits, fixed }: NumberOptions): Intl.NumberFormatOptions {
  if (digits === undefined) return {}
  return { maximumFractionDigits: digits, minimumFractionDigits: fixed ? digits : 0 }
}

export function formatNumber(value: number, options: NumberOptions = {}): string {
  return format({
    ...digitsOf(options),
    ...(options.compact ? { notation: 'compact' } : {}),
  }).format(value)
}

export function formatPercent(ratio: number, options: NumberOptions = {}): string {
  return format({ style: 'percent', ...digitsOf({ digits: 0, ...options }) }).format(ratio)
}

export function formatMoney(
  amount: number,
  currency: string,
  options: { digits?: number; minDigits?: number; compact?: boolean } = {},
): string {
  const { digits, minDigits } = options
  const fraction: Intl.NumberFormatOptions =
    digits !== undefined
      ? { minimumFractionDigits: Math.min(minDigits ?? 2, digits), maximumFractionDigits: digits }
      : minDigits !== undefined
        ? { minimumFractionDigits: minDigits }
        : {}
  return format({
    style: 'currency',
    currency: currency.toUpperCase(),
    ...fraction,
    ...(options.compact ? { notation: 'compact' } : {}),
  }).format(amount)
}

export function formatUsd(amount: number, digits = 2): string {
  return formatMoney(amount, 'USD', { digits })
}

const BYTE_UNITS = ['B', 'KB', 'MB', 'GB', 'TB', 'PB']

export function formatBytes(bytes: number, options: { down?: boolean } = {}): string {
  let value = bytes
  let unit = 0
  while (Math.abs(value) >= 1024 && unit < BYTE_UNITS.length - 1) {
    value /= 1024
    unit++
  }
  const digits = unit === 0 ? 0 : 1
  const shown = options.down ? Math.floor(value * 10 ** digits) / 10 ** digits : value
  return `${formatNumber(shown, { digits })} ${BYTE_UNITS[unit]}`
}
