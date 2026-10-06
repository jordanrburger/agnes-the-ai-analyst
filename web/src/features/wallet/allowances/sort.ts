import type { Allowance } from '../api/allowances'
import { personLabel } from '../ui'
import { compareUtilisation, peakUtilisation, utilisation } from './usage'

export type AllowanceSortKey = 'peak' | 'person' | 'daily' | 'monthly' | 'updated'

export type AllowanceOrder = 'asc' | 'desc'

export interface AllowanceSort {
  key: AllowanceSortKey
  order: AllowanceOrder
}

export const DEFAULT_ALLOWANCE_SORT: AllowanceSort = { key: 'peak', order: 'desc' }

const FIRST_ORDER: Record<AllowanceSortKey, AllowanceOrder> = {
  peak: 'desc',
  person: 'asc',
  daily: 'desc',
  monthly: 'desc',
  updated: 'desc',
}

export function nextOrder(current: AllowanceSort, key: AllowanceSortKey): AllowanceOrder {
  if (current.key !== key) return FIRST_ORDER[key]
  return current.order === 'asc' ? 'desc' : 'asc'
}

function lowestFirst(a: Allowance, b: Allowance, key: AllowanceSortKey): number {
  switch (key) {
    case 'person':
      return personLabel(a.user).localeCompare(personLabel(b.user))
    case 'updated':
      return a.updated_at.localeCompare(b.updated_at)
    case 'daily':
      return -compareUtilisation(
        utilisation(a.daily_usd, a.used_today_usd, a.pending_today_usd),
        utilisation(b.daily_usd, b.used_today_usd, b.pending_today_usd),
      )
    case 'monthly':
      return -compareUtilisation(
        utilisation(a.monthly_usd, a.used_month_usd, a.pending_month_usd),
        utilisation(b.monthly_usd, b.used_month_usd, b.pending_month_usd),
      )
    case 'peak':
      return -compareUtilisation(peakUtilisation(a), peakUtilisation(b))
  }
}

export function sortAllowances(rows: Allowance[], sort: AllowanceSort): Allowance[] {
  const sign = sort.order === 'asc' ? 1 : -1
  return [...rows].sort((a, b) => sign * lowestFirst(a, b, sort.key))
}
