import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { channelKeys, type ChannelThread, type ChannelViewClient } from './channelApi'
import { markTarget, type Feed } from './feed'
import { clearUnreadFrom } from './unreadFrom'
import { useDocumentVisible } from './useDocumentVisible'

export const useReadMarker = ({
  client,
  channelId,
  threadId,
  feed,
  seenTo,
  onMarked,
}: {
  client: ChannelViewClient
  channelId: string
  threadId: string
  feed: Feed | undefined
  seenTo: number
  onMarked: () => void
}) => {
  const queryClient = useQueryClient()
  const visible = useDocumentVisible()
  const marked = useRef(0)
  const { mutate, isPending } = useMutation({
    mutationFn: (seq: number) => client.markRead(threadId, seq),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: (result, seq) => {
      if (window.top === window) clearUnreadFrom(threadId)
      marked.current = Math.max(marked.current, seq)
      queryClient.setQueryData<Feed>(channelKeys.feed(threadId), (prev) =>
        prev ? { ...prev, readSeq: Math.max(prev.readSeq, result.read_seq) } : prev,
      )
      queryClient.setQueriesData<ChannelThread[]>(
        { queryKey: channelKeys.threadsOf(channelId) },
        (prev) =>
          prev?.map((thread) =>
            thread.id === threadId ? { ...thread, unread: result.unread } : thread,
          ),
      )
      onMarked()
    },
  })
  useEffect(() => {
    if (!feed || isPending || !visible) return
    const target = markTarget(feed, seenTo)
    if (target <= feed.readSeq || target <= marked.current) return
    mutate(target)
  }, [feed, seenTo, isPending, visible, mutate])
}
