import type { QueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { chatApi } from './api'

const PREFETCH_FRESH_MS = 10_000

export const historyKey = (chatId: string) => ['chat', 'history', chatId] as const

export const prefetchMainHistory = (queryClient: QueryClient, api: ApiClient, chatId: string) =>
  queryClient
    .query({
      queryKey: historyKey(chatId),
      queryFn: () => chatApi(api).messages(chatId, true),
      staleTime: PREFETCH_FRESH_MS,
    })
    .catch(() => undefined)
