import type { Merchant } from '../api/merchants'
import { MERCHANT_STATUS_TEXT, money, personLabel, utcText, type ControlState } from '../ui'
import type { MerchantStatus } from '../ui/states'

export const STATUS_EXPLANATION: Record<MerchantStatus, string> = {
  observed:
    'Agents can pay this merchant within the usual limits: the Spending Allowance of the person who funds the purchase, the agent’s Spending Mandate and the wallet balance. The merchant has no limit of its own.',
  promoted:
    'On top of the usual limits, the merchant has its own daily and monthly ceiling for all agents together.',
  blocked:
    'The wallet refuses every new purchase from this merchant. Payments already signed can still settle.',
}

export function merchantStatus(m: Pick<Merchant, 'status'>): MerchantStatus | null {
  return m.status === 'observed' || m.status === 'promoted' || m.status === 'blocked'
    ? m.status
    : null
}

export function statusText(m: Pick<Merchant, 'status'>): string {
  const status = merchantStatus(m)
  return status ? MERCHANT_STATUS_TEXT[status] : m.status
}

export function merchantName(m: Pick<Merchant, 'display_name' | 'origin' | 'id'>): string {
  return m.display_name || m.origin || m.id
}

export function ceilingText(m: Pick<Merchant, 'daily_usd' | 'monthly_usd'>): string {
  return `${money(m.daily_usd)} a day · ${money(m.monthly_usd)} a month`
}

export function merchantControlState(m: Merchant): ControlState {
  return {
    limits: statusText(m),
    daily_limit: m.daily_usd === null ? null : money(m.daily_usd),
    monthly_limit: m.monthly_usd === null ? null : money(m.monthly_usd),
    reason: m.status_reason,
    changed_by: m.status_changed_by ? personLabel(m.status_changed_by) : null,
    changed_at: m.status_changed_at ? utcText(m.status_changed_at) : null,
  }
}

export function safeOriginHref(origin: string): string | null {
  try {
    const url = new URL(origin)
    return url.protocol === 'https:' || url.protocol === 'http:' ? origin : null
  } catch {
    return null
  }
}

export function matchesMerchant(m: Merchant, term: string): boolean {
  const q = term.trim().toLowerCase()
  if (!q) return true
  return [m.display_name, m.origin, m.pay_to, m.id].some((v) => (v ?? '').toLowerCase().includes(q))
}
