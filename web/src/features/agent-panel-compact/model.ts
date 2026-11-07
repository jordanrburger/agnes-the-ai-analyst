import { formatUsd } from '../../patterns/numberFormat'
import { itemTrouble, type ReachItem } from '../agent-conversation/reachTrouble'

export type CardKey =
  | 'works'
  | 'activity'
  | 'progress'
  | 'outputs'
  | 'schedule'
  | 'budget'
  | 'settings'

const CLOSED_BY_DEFAULT: ReadonlySet<CardKey> = new Set(['settings'])
const CARDS_KEY = 'agnes:agent-panel-cards'

export const COMPACT_DOCK_QUERY = '(min-width: 1024px)'

export const REFRESH_MS = 30_000

const CARD_KEYS: readonly CardKey[] = [
  'works',
  'activity',
  'progress',
  'outputs',
  'schedule',
  'budget',
  'settings',
]

const readCards = (): Partial<Record<CardKey, boolean>> => {
  try {
    const parsed: unknown = JSON.parse(window.localStorage.getItem(CARDS_KEY) ?? '{}')
    if (!parsed || typeof parsed !== 'object') return {}
    return Object.fromEntries(
      CARD_KEYS.flatMap((key) => {
        const value: unknown = Reflect.get(parsed, key)
        return typeof value === 'boolean' ? [[key, value]] : []
      }),
    )
  } catch {
    return {}
  }
}

export const cardOpen = (key: CardKey): boolean => readCards()[key] ?? !CLOSED_BY_DEFAULT.has(key)

export const rememberCard = (key: CardKey, open: boolean) => {
  try {
    window.localStorage.setItem(CARDS_KEY, JSON.stringify({ ...readCards(), [key]: open }))
  } catch {
    return
  }
}

export const reconnectCount = (items: readonly ReachItem[], owner: string | null): number =>
  items.filter((item) => itemTrouble(item, owner) !== null).length

export interface BudgetUsage {
  amount_usd: string
  period: string
  settled_usd?: string | null
  pending_usd?: string | null
}

export interface BudgetFigures {
  spentShare: number
  label: string
}

const usd = (raw: string | null | undefined): number => {
  const value = Number(raw ?? 0)
  return Number.isFinite(value) ? value : 0
}

export function budgetFigures(budget: BudgetUsage): BudgetFigures {
  const amount = usd(budget.amount_usd)
  const spent = usd(budget.settled_usd) + usd(budget.pending_usd)
  const window = budget.period === 'monthly' ? ' this month' : ''
  return {
    spentShare: amount > 0 ? Math.min(100, (spent / amount) * 100) : 0,
    label: `${formatUsd(spent)} of ${formatUsd(amount)}${window}`,
  }
}

export type TokenCap = { ok: true; value: number | null } | { ok: false }

export function parseTokenCap(raw: string): TokenCap {
  const cleaned = raw.replace(/[\s,_]/g, '')
  if (cleaned === '' || cleaned === '0') return { ok: true, value: null }
  if (!/^\d+$/.test(cleaned)) return { ok: false }
  const value = Number(cleaned)
  return Number.isSafeInteger(value) ? { ok: true, value } : { ok: false }
}
