import type { MerchantStatus } from '../ui/states'

export interface MerchantSearch {
  q?: string
  status?: MerchantStatus
}

export const MERCHANT_STATUSES: readonly MerchantStatus[] = ['observed', 'promoted', 'blocked']

export const SEARCH_MAX = 200

function validQuery(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined
  return value.trim() !== '' && value.length <= SEARCH_MAX ? value : undefined
}

function validStatus(value: unknown): MerchantStatus | undefined {
  const items: unknown[] = Array.isArray(value) ? value : [value]
  return MERCHANT_STATUSES.find((status) => items.includes(status))
}

export function validateMerchantSearch(raw: Record<string, unknown>): MerchantSearch {
  const out: MerchantSearch = {}
  const q = validQuery(raw.q)
  if (q !== undefined) out.q = q
  const status = validStatus(raw.status)
  if (status) out.status = status
  return out
}

export function isFiltered(search: MerchantSearch): boolean {
  return search.q !== undefined || search.status !== undefined
}

const MERCHANT_ID = /^[A-Za-z0-9_-]{1,64}$/

export function purchasesHref(merchantId: string): string | null {
  return MERCHANT_ID.test(merchantId) ? `/wallet/purchases?merchant=${merchantId}` : null
}
