import type { PaymentState, PurchaseOrder, PurchaseSort } from '../api/purchases'
import { listSearch } from '../../../patterns/listState'

export interface PurchaseSearch {
  user?: string
  agent?: string
  merchant?: string
  mandate?: string
  state?: PaymentState[]
  since?: string
  until?: string
  sort?: PurchaseSort
  order?: PurchaseOrder
  q?: string
}

export const PAYMENT_STATES: readonly PaymentState[] = [
  'reserved',
  'signed',
  'settled',
  'released',
  'refused',
]

export const UNRESOLVED_STATES: readonly PaymentState[] = ['reserved', 'signed']

export const DEFAULT_SORT: PurchaseSort = 'reserved_at'
export const DEFAULT_ORDER: PurchaseOrder = 'desc'

const ID_PATTERN = /^[A-Za-z0-9_-]{1,64}$/
const DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/
const TIMESTAMP_PATTERN = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:\d{2})$/
const ID_KEYS = ['user', 'agent', 'merchant', 'mandate'] as const

export type PurchaseIdKey = (typeof ID_KEYS)[number]

function scalar(value: unknown): string | undefined {
  if (typeof value === 'string') return value
  if (typeof value === 'number' && Number.isInteger(value) && value >= 0) return String(value)
  return undefined
}

export function validId(value: unknown): string | undefined {
  const text = scalar(value)
  return text !== undefined && ID_PATTERN.test(text) ? text : undefined
}

export function validDate(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined
  if (DATE_PATTERN.test(value)) {
    const date = new Date(`${value}T00:00:00Z`)
    if (Number.isNaN(date.getTime())) return undefined
    return date.toISOString().slice(0, 10) === value ? value : undefined
  }
  if (!TIMESTAMP_PATTERN.test(value)) return undefined
  const time = new Date(value)
  if (Number.isNaN(time.getTime())) return undefined
  return validDate(value.slice(0, 10)) ? value : undefined
}

export function isPlainDate(value: string): boolean {
  return DATE_PATTERN.test(value)
}

function validStates(value: unknown): PaymentState[] | undefined {
  const items: unknown[] = Array.isArray(value) ? value : [value]
  const states = PAYMENT_STATES.filter((state) => items.includes(state))
  return states.length > 0 ? states : undefined
}

export function validatePurchaseSearch(raw: Record<string, unknown>): PurchaseSearch {
  const out: PurchaseSearch = {}
  for (const key of ID_KEYS) {
    const id = validId(raw[key])
    if (id !== undefined) out[key] = id
  }
  const state = validStates(raw.state)
  if (state) out.state = state
  const since = validDate(raw.since)
  if (since) out.since = since
  const until = validDate(raw.until)
  if (until) out.until = until
  if (raw.sort === 'reserved_at' || raw.sort === 'amount') out.sort = raw.sort
  if (raw.order === 'asc' || raw.order === 'desc') out.order = raw.order
  const { q } = listSearch(raw)
  if (q) out.q = q
  return out
}

export function utcDaysAgo(days: number, now: Date = new Date()): string {
  const day = new Date(now.getTime())
  day.setUTCDate(day.getUTCDate() - days)
  return day.toISOString().slice(0, 10)
}

export const PRESETS: {
  id: string
  label: string
  apply: (s: PurchaseSearch) => PurchaseSearch
}[] = [
  {
    id: 'largest',
    label: 'Largest',
    apply: (search) => ({ ...search, sort: 'amount', order: 'desc' }),
  },
  {
    id: 'last-7-days',
    label: 'Last 7 days',
    apply: (search) => ({ ...search, since: utcDaysAgo(6), until: undefined }),
  },
  {
    id: 'unresolved',
    label: 'Unresolved',
    apply: (search) => ({ ...search, state: [...UNRESOLVED_STATES] }),
  },
]

export function compactSearch(search: PurchaseSearch): PurchaseSearch {
  const out: PurchaseSearch = {}
  for (const [key, value] of Object.entries(search) as [keyof PurchaseSearch, unknown][]) {
    if (value === undefined || (Array.isArray(value) && value.length === 0)) continue
    Object.assign(out, { [key]: value })
  }
  return out
}

export function isFiltered(search: PurchaseSearch): boolean {
  return Object.keys(compactSearch(search)).length > 0
}
