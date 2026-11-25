import { useQuery, useQueryClient } from '@tanstack/react-query'
import { fetchDeck, type DeckApi, type DeckPreview } from './api'
import type { DeckTarget } from './events'

/** A ready deck is re-fetched this often while its pane is open: the fetch
 *  renews the server's 24-hour binding of the slide URLs to this deck, so a
 *  pane left open overnight can still load a slide it has not shown yet. */
export const READY_REFRESH_MS = 60 * 60 * 1000

/** Fetch a deck, polling while the server renders it. A poll passes the key
 *  the previous answer carried, so the server skips re-reading the file.
 *  `revision` bumps on every open and every turn end: the file may have been
 *  rewritten, and a new query key has no cached answer, so that fetch goes
 *  without a key and the server re-reads the file. `retry` asks the server to
 *  forget a recent failure of its own (a timeout, a crashed render) first. */
export function useDeck(api: DeckApi, target: DeckTarget | null, revision: number, retry = false) {
  const queryClient = useQueryClient()
  const queryKey = ['deck-preview', target?.chatId, target?.path, revision] as const
  return useQuery({
    queryKey,
    enabled: target !== null,
    queryFn: () => {
      if (!target) throw new Error('no deck selected')
      const known = queryClient.getQueryData<DeckPreview>(queryKey)?.key ?? undefined
      // Only the first fetch of a retry revision asks; its polls must not keep
      // clearing the render they are waiting on.
      return fetchDeck(api, target.chatId, target.path, known, retry && !known)
    },
    refetchInterval: (query) => {
      const data = query.state.data
      if (data?.status === 'rendering') return data.retry_after_ms ?? 1500
      return data?.status === 'ready' ? READY_REFRESH_MS : false
    },
    // A hidden tab is exactly the pane left open overnight.
    refetchIntervalInBackground: true,
  })
}
