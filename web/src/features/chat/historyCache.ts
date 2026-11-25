import type { QueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { chatApi, type HistoryPage } from './api'

const PREFETCH_FRESH_MS = 10_000

const prefetched = new Map<string, number>()

export const historyKey = (chatId: string) => ['chat', 'history', chatId] as const

export const prefetchMainHistory = (queryClient: QueryClient, api: ApiClient, chatId: string) =>
  queryClient
    .query({
      queryKey: historyKey(chatId),
      queryFn: async () => {
        const page = await chatApi(api).messages(chatId, true)
        const now = Date.now()
        for (const [id, at] of prefetched) if (now - at > PREFETCH_FRESH_MS) prefetched.delete(id)
        prefetched.set(chatId, now)
        return page
      },
      staleTime: PREFETCH_FRESH_MS,
    })
    .catch(() => undefined)

export const takePrefetchedHistory = (
  queryClient: QueryClient,
  chatId: string,
): HistoryPage | undefined => {
  const at = prefetched.get(chatId)
  prefetched.delete(chatId)
  if (at === undefined || Date.now() - at > PREFETCH_FRESH_MS) return undefined
  return queryClient.getQueryData<HistoryPage>(historyKey(chatId))
}
