import { useQuery } from '@tanstack/react-query'
import type { ChatApi } from './api'
import { isConvertible, pickConversion, pollDelay } from './uploadConversion'

const FRESH_MESSAGE_MS = 300_000
const EMPTY_POLLS = 12
const MAX_POLLS = 60

export const useSentConversions = (
  client: ChatApi,
  chatId: string | null,
  names: readonly string[],
  createdAt: string | undefined,
) => {
  const convertible = names.filter(isConvertible)
  const created = createdAt ? Date.parse(createdAt) : Number.NaN
  const fresh = Number.isNaN(created) || Date.now() - created < FRESH_MESSAGE_MS
  const query = useQuery({
    queryKey: ['chat', 'uploads', 'sent', chatId],
    queryFn: () => client.uploads(),
    enabled: convertible.length > 0 && chatId !== null,
    gcTime: 60_000,
    staleTime: 0,
    retry: false,
    meta: { errorShownInline: true },
    refetchInterval: (current) => {
      if (current.state.status === 'error') return false
      if (current.state.dataUpdateCount >= MAX_POLLS) return false
      const rows = current.state.data
      if (!rows) return pollDelay(current.state.dataUpdateCount)
      const states = convertible.map((name) => pickConversion(rows, name, chatId))
      const waiting = states.some(
        (state) =>
          state === 'pending' ||
          (state === null && fresh && current.state.dataUpdateCount < EMPTY_POLLS),
      )
      return waiting ? pollDelay(current.state.dataUpdateCount) : false
    },
  })
  const rows = query.data
  return (name: string) => (rows && isConvertible(name) ? pickConversion(rows, name, chatId) : null)
}
