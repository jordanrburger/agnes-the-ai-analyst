import { formatMoney, formatNumber } from '../../patterns/numberFormat'

const CURRENCIES: ReadonlySet<string> = new Set([
  'aud',
  'brl',
  'cad',
  'chf',
  'cny',
  'czk',
  'dkk',
  'eur',
  'gbp',
  'hkd',
  'huf',
  'inr',
  'jpy',
  'krw',
  'mxn',
  'nok',
  'nzd',
  'pln',
  'ron',
  'sek',
  'sgd',
  'usd',
  'zar',
])

const COMPACT_FROM = 1_000_000

export const currencyOf = (column: string): string | null =>
  column
    .toLowerCase()
    .split(/[^a-z]+/)
    .find((word) => CURRENCIES.has(word)) ?? null

export const withoutCurrency = (column: string): string => {
  const kept = column
    .split(/([^A-Za-z]+)/)
    .filter((word) => !CURRENCIES.has(word.toLowerCase()))
    .join('')
    .replace(/^[^A-Za-z0-9]+|[^A-Za-z0-9]+$/g, '')
  return kept || column
}

export const keyNumberText = (value: number, column: string) => {
  const currency = currencyOf(column)
  const digits = Math.abs(value) < 1 ? 6 : 2
  const compact = Math.abs(value) >= COMPACT_FROM
  const exact = currency
    ? formatMoney(value, currency, { digits, minDigits: 0 })
    : formatNumber(value, { digits })
  const shown = compact
    ? currency
      ? formatMoney(value, currency, { compact: true, digits: 1, minDigits: 0 })
      : formatNumber(value, { compact: true, digits: 1 })
    : exact
  return { shown, exact }
}
