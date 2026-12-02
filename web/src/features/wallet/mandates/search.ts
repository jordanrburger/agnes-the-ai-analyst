import type { MandateStatus } from '../api/mandates'
import { validId } from '../purchases/search'
import { listSearch } from '../../../patterns/listState'

export interface MandateSearch {
  status?: MandateStatus
  user?: string
  agent?: string
  mandate?: string
  q?: string
}

export const MANDATE_STATUSES: readonly MandateStatus[] = ['active', 'revoked', 'expired']

export const MANDATE_ID_KEYS = ['user', 'agent', 'mandate'] as const

export type MandateIdKey = (typeof MANDATE_ID_KEYS)[number]

export function validateMandateSearch(raw: Record<string, unknown>): MandateSearch {
  const out: MandateSearch = {}
  const status = MANDATE_STATUSES.find((s) => s === raw.status)
  if (status) out.status = status
  for (const key of MANDATE_ID_KEYS) {
    const id = validId(raw[key])
    if (id !== undefined) out[key] = id
  }
  const { q } = listSearch(raw)
  if (q) out.q = q
  return out
}

export function compactMandateSearch(search: MandateSearch): MandateSearch {
  const out: MandateSearch = {}
  if (search.status) out.status = search.status
  for (const key of MANDATE_ID_KEYS) {
    const id = search[key]
    if (id) out[key] = id
  }
  if (search.q) out.q = search.q
  return out
}

export function isMandateFiltered(search: MandateSearch): boolean {
  return Object.keys(compactMandateSearch(search)).length > 0
}
