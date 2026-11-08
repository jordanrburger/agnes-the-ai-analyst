import { formatUsd } from '../../patterns/numberFormat'
import { itemTrouble, type ReachItem } from '../agent-conversation/reachTrouble'
import type { AsksBefore } from './api'

type AsksBeforeLevel = AsksBefore['effective']

export type CardKey =
  | 'works'
  | 'activity'
  | 'progress'
  | 'outputs'
  | 'schedule'
  | 'budget'
  | 'about'

const CARDS_KEY = 'agnes:agent-panel-cards'

export const COMPACT_DOCK_QUERY = '(min-width: 1024px)'

export const REFRESH_MS = 30_000

const CARD_KEYS: readonly CardKey[] = [
  'about',
  'works',
  'activity',
  'progress',
  'outputs',
  'schedule',
  'budget',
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

export const USE_DEFAULT = 'default'

export const ASKS_BEFORE_OPTIONS: { value: AsksBeforeLevel; label: string }[] = [
  { value: 'ask', label: 'Every action' },
  { value: 'except_critical', label: 'Critical actions and what it does on its own' },
  { value: 'everything', label: 'Only deleting, sharing with everyone and plans' },
]

export const asksBeforeLevel = (value: string | null | undefined): AsksBeforeLevel | null =>
  ASKS_BEFORE_OPTIONS.find((option) => option.value === value)?.value ?? null
