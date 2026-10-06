import type { WalletOverview } from '../api/overview'

export const RECONCILIATION_PATH = '/wallet/reconciliation'

function purchasesHref(params: [string, string][]): string {
  return `/wallet/purchases?${new URLSearchParams(params).toString()}`
}

function utcDay(at: string): string | null {
  const date = new Date(at)
  return Number.isNaN(date.getTime()) ? null : date.toISOString().slice(0, 10)
}

export const PENDING_HREF = purchasesHref([
  ['state', 'reserved'],
  ['state', 'signed'],
])

export const SIGNED_HREF = purchasesHref([['state', 'signed']])

function settledSince(since: string | null): string {
  return purchasesHref(
    since
      ? [
          ['state', 'settled'],
          ['since', since],
        ]
      : [['state', 'settled']],
  )
}

export function settledHrefs(current: WalletOverview['current']): { today: string; month: string } {
  const day = utcDay(current.as_of)
  return {
    today: settledSince(day),
    month: settledSince(day ? `${day.slice(0, 7)}-01` : null),
  }
}
