import { formatUsd } from '../../patterns/numberFormat'
import { itemTrouble, type ReachItem } from '../agent-conversation/reachTrouble'

export type CardKey =
  | 'works'
  | 'activity'
  | 'outputs'
  | 'schedule'
  | 'budget'
  | 'admin'
  | 'about'
  | 'place'
  | 'responsibilities'
  | 'reach'

const CARDS_KEY = 'agnes:agent-panel-cards'

export const COMPACT_DOCK_QUERY = '(min-width: 1440px)'

export const REFRESH_MS = 30_000

const CARD_KEYS: readonly CardKey[] = [
  'about',
  'works',
  'activity',
  'outputs',
  'schedule',
  'budget',
  'admin',
  'place',
  'responsibilities',
  'reach',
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

export const cardOpen = (key: CardKey): boolean => readCards()[key] ?? true

export const rememberCard = (key: CardKey, open: boolean) => {
  try {
    window.localStorage.setItem(CARDS_KEY, JSON.stringify({ ...readCards(), [key]: open }))
  } catch {
    return
  }
}

export const reconnectCount = (items: readonly ReachItem[], owner: string | null): number =>
  items.filter((item) => !item.deleted && itemTrouble(item, owner) !== null).length

export interface BudgetUsage {
  amount_usd: string
  period: string
  settled_usd?: string | null
  pending_usd?: string | null
}

export interface BudgetFigures {
  spentShare: number
  spent: number
  amount: number
  monthly: boolean
}

const usd = (raw: string | null | undefined): number => {
  const value = Number(raw ?? 0)
  return Number.isFinite(value) ? value : 0
}

export function budgetFigures(budget: BudgetUsage): BudgetFigures {
  const amount = usd(budget.amount_usd)
  const spent = usd(budget.settled_usd) + usd(budget.pending_usd)
  return {
    spentShare: amount > 0 ? Math.min(100, (spent / amount) * 100) : 0,
    spent,
    amount,
    monthly: budget.period === 'monthly',
  }
}

export const budgetLabel = ({ spent, amount, monthly }: BudgetFigures): string =>
  `${formatUsd(spent)} of ${formatUsd(amount)}${monthly ? ' this month' : ''}`

export const spendableBudgets = <T extends { status: string; expires_at: string }>(
  budgets: readonly T[],
  now: number,
): T[] =>
  budgets.filter((budget) => budget.status === 'active' && Date.parse(budget.expires_at) > now)
