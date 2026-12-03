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
  options: {
    digits?: number
    minDigits?: number
    compact?: boolean
    signed?: boolean
    narrow?: boolean
  } = {},
): string {
  const { digits, minDigits } = options
  const fraction: Intl.NumberFormatOptions =
    digits !== undefined
      ? { minimumFractionDigits: Math.min(minDigits ?? 2, digits), maximumFractionDigits: digits }
      : minDigits !== undefined
        ? { minimumFractionDigits: minDigits }
        : {}
  const text = format({
    style: 'currency',
    currency: currency.toUpperCase(),
    ...fraction,
    ...(options.compact ? { notation: 'compact' } : {}),
    ...(options.signed ? { signDisplay: 'exceptZero' } : {}),
    ...(options.narrow ? { currencyDisplay: 'narrowSymbol' } : {}),
  }).format(amount)
  return options.signed ? text.replace('-', '\u2212') : text
}

export function formatUsd(amount: number, digits = 2): string {
  return formatMoney(amount, 'USD', { digits })
}

export function currencySymbol(currency: string): string {
  const code = currency.toUpperCase()
  const parts = format({ style: 'currency', currency: code }).formatToParts(0)
  return parts.find((part) => part.type === 'currency')?.value ?? code
}

export function formatAmountInput(amount: number, digits = 2): string {
  return format({
    useGrouping: false,
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(amount)
}

function separatorsOf(locale?: string): { decimal: string; group: string } {
  const parts = new Intl.NumberFormat(locale).formatToParts(1234567.5)
  return {
    decimal: parts.find((part) => part.type === 'decimal')?.value ?? '.',
    group: parts.find((part) => part.type === 'group')?.value ?? ',',
  }
}

const SPACES = /[\s\u00a0\u202f]/g

export function parseAmountInput(text: string, locale?: string): number | null {
  const { decimal, group } = separatorsOf(locale)
  const spaced = /^[\s\u00a0\u202f]$/.test(group)
  const stripped = text.replace(SPACES, '').replace(/[^\d.,'’-]/g, '')
  const negative = stripped.startsWith('-')
  const body = negative ? stripped.slice(1) : stripped
  if (body === '' || body.includes('-')) return null
  const escapedGroup = group.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const grouped = new RegExp(`^\\d{1,3}(?:${escapedGroup}\\d{3})+$`)
  const lone =
    !spaced && !body.includes(decimal) && body.split(group).length === 2 && !grouped.test(body)
  const halves = (lone ? body.replace(group, decimal) : body).split(decimal)
  if (halves.length > 2) return null
  const whole = halves[0] ?? ''
  const fraction = halves[1] ?? ''
  if (!/^\d*$/.test(fraction)) return null
  let digits = whole
  if (!spaced && whole.includes(group)) {
    if (!grouped.test(whole)) return null
    digits = whole.split(group).join('')
  }
  if (!/^\d*$/.test(digits) || (digits === '' && fraction === '')) return null
  const value = Number(`${digits || '0'}.${fraction || '0'}`)
  if (!Number.isFinite(value)) return null
  return negative ? -value : value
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
