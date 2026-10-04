import type { components } from '../../../api/schema'
import { call, type ApiClient } from './client'

export type WalletNotice = components['schemas']['WalletNoticeView']

export const NOTICE_LIMIT = 200

export type NoticeCursor = { before: string; id: string }

export const noticesKeys = {
  all: ['wallet', 'notices'] as const,
  list: (kind: string) => ['wallet', 'notices', kind] as const,
}

export function noticesApi(api: ApiClient) {
  return {
    list: async (kind: string, cursor?: NoticeCursor): Promise<WalletNotice[]> => {
      const query = {
        limit: NOTICE_LIMIT,
        ...(kind ? { kind } : {}),
        ...(cursor ? { before: cursor.before, before_id: cursor.id } : {}),
      }
      const body = await call(api.GET('/api/v1/wallet/notices', { params: { query } }))
      return body.notices
    },
  }
}

export type NoticesApi = ReturnType<typeof noticesApi>
