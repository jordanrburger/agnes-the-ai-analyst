import { useQuery, useQueryClient } from '@tanstack/react-query'
import { fetchDeck, type DeckApi, type DeckPreview } from './api'
import type { DeckTarget } from './events'

/** Fetch a deck, polling while the server renders it. A poll passes the key
 *  the previous answer carried, so the server skips re-reading the file.
 *  `revision` bumps on every open and every turn end: the file may have been
 *  rewritten, and a new query key has no cached answer, so that fetch goes
 *  without a key and the server re-reads the file. */
export function useDeck(api: DeckApi, target: DeckTarget | null, revision: number) {
  const queryClient = useQueryClient()
  const queryKey = ['deck-preview', target?.chatId, target?.path, revision] as const
  return useQuery({
    queryKey,
    enabled: target !== null,
    queryFn: () => {
      if (!target) throw new Error('no deck selected')
      const known = queryClient.getQueryData<DeckPreview>(queryKey)?.key ?? undefined
      return fetchDeck(api, target.chatId, target.path, known)
    },
    refetchInterval: (query) =>
      query.state.data?.status === 'rendering' ? (query.state.data.retry_after_ms ?? 1500) : false,
  })
}
