import type { components } from '../../../api/schema'
import { withSearch } from '../../../patterns/listState'
import type { NoticeSearch } from '../notices/search'
import { call, type ApiClient } from './client'

export type WalletNotice = components['schemas']['WalletNoticeView']
export type NoticeControlResult = components['schemas']['NoticeControlResult']

export const NOTE_MAX = 1000

export const NOTICE_LIMIT = 200

export type NoticeCursor = { before: string; id: string }

export const noticesKeys = {
  all: ['wallet', 'notices'] as const,
  list: (filter: NoticeSearch) =>
    ['wallet', 'notices', 'list', filter.kind ?? '', filter.status ?? '', filter.q ?? ''] as const,
}

export function noticesApi(api: ApiClient) {
  return {
    list: async (filter: NoticeSearch, cursor?: NoticeCursor): Promise<WalletNotice[]> => {
      const query = {
        limit: NOTICE_LIMIT,
        ...(filter.kind ? { kind: filter.kind } : {}),
        ...(filter.status ? { status: filter.status } : {}),
        ...withSearch(filter.q),
        ...(cursor ? { before: cursor.before, before_id: cursor.id } : {}),
      }
      const body = await call(api.GET('/api/v1/wallet/notices', { params: { query } }))
      return body.notices
    },
    acknowledge: (id: string): Promise<NoticeControlResult> =>
      call(
        api.PUT('/api/v1/wallet/notices/{notice_id}/acknowledgement', {
          params: { path: { notice_id: id } },
        }),
      ),
    resolve: (id: string, note: string): Promise<NoticeControlResult> =>
      call(
        api.PUT('/api/v1/wallet/notices/{notice_id}/resolution', {
          params: { path: { notice_id: id } },
          body: { note: note.trim() },
        }),
      ),
  }
}

export type NoticesApi = ReturnType<typeof noticesApi>
