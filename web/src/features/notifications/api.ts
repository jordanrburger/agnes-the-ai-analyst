import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'
import type { BellCounts } from './railBadge'

export type NotificationItem = components['schemas']['NotificationItem']
export type NotificationPage = components['schemas']['NotificationList']
export type Section = 'needs_you' | 'updates'

export const PAGE_SIZE = 50
export const NEEDS_YOU_LIMIT = 200

export function notificationsApi(api: ApiClient) {
  return {
    list: (section: Section, before?: string): Promise<NotificationPage> => {
      const limit = section === 'needs_you' ? NEEDS_YOU_LIMIT : PAGE_SIZE
      return unwrap(
        api.GET('/api/notifications', {
          params: { query: before ? { limit, section, before } : { limit, section } },
        }),
      )
    },
    unreadCount: (): Promise<BellCounts> => unwrap(api.GET('/api/notifications/unread-count')),
    markRead: (id: string) =>
      unwrap(
        api.POST('/api/notifications/{notification_id}/read', {
          params: { path: { notification_id: id } },
        }),
      ),
    markUnread: (id: string) =>
      unwrap(
        api.POST('/api/notifications/{notification_id}/unread', {
          params: { path: { notification_id: id } },
        }),
      ),
    remove: (id: string, init: { keepalive?: boolean } = {}) =>
      unwrap(
        api.DELETE('/api/notifications/{notification_id}', {
          params: { path: { notification_id: id } },
          ...init,
        }),
      ),
    removeReadUpdates: () =>
      unwrap(
        api.DELETE('/api/notifications', { params: { query: { section: 'updates', read: true } } }),
      ),
    seen: async (): Promise<void> => {
      const loose = api as unknown as { POST: (path: string) => Promise<unknown> }
      try {
        await loose.POST('/api/notifications/seen')
      } catch {
        return
      }
    },
    markAllRead: (section: Section) =>
      unwrap(api.POST('/api/notifications/read-all', { params: { query: { section } } })),
  }
}
