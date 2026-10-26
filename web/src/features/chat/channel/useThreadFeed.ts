import { useQuery, useQueryClient } from '@tanstack/react-query'
import { channelKeys, type ChannelThread, type ChannelViewClient } from './channelApi'
import { FETCH_LIMIT, applyIdleState, applyPage, initialFeed, stateMoved, type Feed } from './feed'
import { pollDelay } from './poll'
import { usePollBackoff } from './usePollBackoff'

export const syncFeed = async (
  client: ChannelViewClient,
  thread: ChannelThread,
  previous: Feed | undefined,
): Promise<Feed> => {
  if (previous) {
    const state = await client.state(thread.id)
    if (!stateMoved(previous, state)) return applyIdleState(previous, state)
  }
  let feed = previous ?? initialFeed(thread)
  for (;;) {
    const page = await client.messages(thread.id, feed.fetchedTo, FETCH_LIMIT)
    feed = applyPage(feed, page)
    if (!page.has_more || page.data.length === 0) return feed
  }
}

export const useThread = (client: ChannelViewClient, threadId: string | null) =>
  useQuery({
    queryKey: channelKeys.thread(threadId ?? ''),
    queryFn: () => client.thread(threadId ?? ''),
    enabled: threadId !== null,
    retry: false,
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    meta: { errorShownInline: true },
  })

export const useThreadFeed = (client: ChannelViewClient, thread: ChannelThread | undefined) => {
  const queryClient = useQueryClient()
  const poll = usePollBackoff(pollDelay)
  const id = thread?.id ?? ''
  return useQuery({
    queryKey: channelKeys.feed(id),
    queryFn: poll.track(() => {
      if (!thread) throw new Error('thread not loaded')
      return syncFeed(client, thread, queryClient.getQueryData<Feed>(channelKeys.feed(id)))
    }),
    enabled: thread !== undefined,
    retry: false,
    refetchInterval: poll.interval,
    refetchIntervalInBackground: true,
    refetchOnWindowFocus: true,
    meta: { errorShownInline: true },
  })
}
