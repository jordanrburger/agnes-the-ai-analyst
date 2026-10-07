import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'

export type NotificationItem = components['schemas']['NotificationItem']
export type NotificationPage = components['schemas']['NotificationList']

export const PAGE_SIZE = 50

export function notificationsApi(api: ApiClient) {
  return {
    list: (before?: string): Promise<NotificationPage> =>
      unwrap(
        api.GET('/api/notifications', {
          params: { query: before ? { limit: PAGE_SIZE, before } : { limit: PAGE_SIZE } },
        }),
      ),
    unreadCount: async (): Promise<number> =>
      (await unwrap(api.GET('/api/notifications/unread-count'))).count,
    markRead: (id: string) =>
      unwrap(
        api.POST('/api/notifications/{notification_id}/read', {
          params: { path: { notification_id: id } },
        }),
      ),
    markAllRead: () => unwrap(api.POST('/api/notifications/read-all')),
  }
}
