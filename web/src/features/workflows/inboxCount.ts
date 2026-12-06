import type { QueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { notificationsApi } from '../notifications/api'
import { syncRailBadge } from '../notifications/railBadge'

export function refreshInboxCount(api: ApiClient, queryClient: QueryClient): void {
  void queryClient.invalidateQueries({ queryKey: ['notifications'] })
  try {
    void notificationsApi(api)
      .unreadCount()
      .then((counts) => syncRailBadge(counts))
      .catch(() => undefined)
  } catch {
    return
  }
}
