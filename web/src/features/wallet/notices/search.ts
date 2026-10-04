import { NOTICE_KIND_IDS } from './kinds'

export interface NoticeSearch {
  kind?: string
}

export function validateNoticeSearch(raw: Record<string, unknown>): NoticeSearch {
  const kind = NOTICE_KIND_IDS.find((k) => k === raw.kind)
  return kind ? { kind } : {}
}
