import { NOTICE_KIND_IDS } from './kinds'
import { listSearch } from '../../../patterns/listState'

export const NOTICE_STATUSES = ['open', 'unresolved', 'acknowledged', 'resolved'] as const

export type NoticeStatus = (typeof NOTICE_STATUSES)[number]

export interface NoticeSearch {
  kind?: string
  status?: NoticeStatus
  q?: string
}

export function validateNoticeSearch(raw: Record<string, unknown>): NoticeSearch {
  const kind = NOTICE_KIND_IDS.find((k) => k === raw.kind)
  const status = NOTICE_STATUSES.find((s) => s === raw.status)
  const { q } = listSearch(raw)
  return { ...(kind ? { kind } : {}), ...(status ? { status } : {}), ...(q ? { q } : {}) }
}
