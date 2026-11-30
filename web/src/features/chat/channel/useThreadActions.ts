import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  CHANGE_TOPIC_FAILED,
  LOAD_EARLIER_FAILED,
  RENAME_TOPIC_FAILED,
  STOP_FAILED,
  failureText,
  lockCodeOf,
  postErrorText,
  savedMessageOf,
} from './channelCopy'
import {
  channelKeys,
  type ChannelMessage,
  type ChannelThread,
  type ChannelTurn,
  type ChannelViewClient,
} from './channelApi'
import { PAGE, mergeMessages, prependEarlier, type Feed } from './feed'

export const useThreadActions = ({
  client,
  channelId,
  thread,
}: {
  client: ChannelViewClient
  channelId: string
  thread: ChannelThread
}) => {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const feedKey = channelKeys.feed(thread.id)

  const refreshFeed = () => void queryClient.invalidateQueries({ queryKey: feedKey })
  const settleLock = (failure: unknown) => {
    if (lockCodeOf(failure))
      void queryClient.invalidateQueries({ queryKey: channelKeys.channel(channelId) })
  }

  const addPosted = (message: ChannelMessage, turn: ChannelTurn | null) => {
    queryClient.setQueryData<Feed>(feedKey, (prev) =>
      prev
        ? { ...prev, messages: mergeMessages(prev.messages, [message]), turn: turn ?? prev.turn }
        : prev,
    )
    refreshFeed()
  }

  const post = useMutation({
    mutationFn: (text: string) => client.post(thread.id, text),
    meta: { success: { inPlace: true }, errorShownInline: true },
  })
  const stopTurn = useMutation({
    mutationFn: (turnId: string) => client.stop(turnId),
    meta: { success: { inPlace: true }, errorShownInline: true },
  })
  const update = useMutation({
    mutationFn: (body: { title?: string; closed?: boolean }) =>
      client.updateThread(thread.id, body),
    meta: { success: { inPlace: true }, errorShownInline: true },
  })

  const earlier = useMutation({
    mutationFn: (firstSeq: number) => {
      const upto = firstSeq - 1
      const after = Math.max(0, upto - PAGE)
      return client.messages(thread.id, after, upto - after)
    },
    meta: { success: { inPlace: true }, errorShownInline: true },
  })

  const loadEarlier = async (firstSeq: number): Promise<void> => {
    setError(null)
    try {
      const page = await earlier.mutateAsync(firstSeq)
      queryClient.setQueryData<Feed>(feedKey, (prev) => (prev ? prependEarlier(prev, page) : prev))
    } catch (failure) {
      settleLock(failure)
      if (!lockCodeOf(failure)) setError(LOAD_EARLIER_FAILED)
    }
  }

  const send = async (text: string): Promise<boolean> => {
    setError(null)
    try {
      const result = await post.mutateAsync(text)
      addPosted(result.message, result.turn ?? null)
      return true
    } catch (failure) {
      settleLock(failure)
      const saved = savedMessageOf(failure)
      if (saved) addPosted(saved, null)
      if (!lockCodeOf(failure)) setError(postErrorText(failure, saved !== null))
      return saved !== null
    }
  }

  const stop = async (turnId: string): Promise<void> => {
    setError(null)
    try {
      await stopTurn.mutateAsync(turnId)
      refreshFeed()
    } catch (failure) {
      settleLock(failure)
      if (!lockCodeOf(failure)) setError(STOP_FAILED)
    }
  }

  const patch = async (
    body: { title?: string; closed?: boolean },
    failureCopy: string,
  ): Promise<boolean> => {
    setError(null)
    try {
      const updated = await update.mutateAsync(body)
      queryClient.setQueryData(channelKeys.thread(thread.id), updated)
      queryClient.setQueryData<Feed>(feedKey, (prev) =>
        prev ? { ...prev, closed: Boolean(updated.closed_at) } : prev,
      )
      void queryClient.invalidateQueries({ queryKey: channelKeys.threadsOf(channelId) })
      return true
    } catch (failure) {
      settleLock(failure)
      if (!lockCodeOf(failure)) setError(failureText(failure, failureCopy))
      return false
    }
  }

  return {
    error,
    clearError: () => setError(null),
    reportError: setError,
    sending: post.isPending,
    stopping: stopTurn.isPending,
    loadingEarlier: earlier.isPending,
    loadEarlier,
    updating: update.isPending,
    send,
    stop,
    rename: (title: string) => patch({ title }, RENAME_TOPIC_FAILED),
    setClosed: (closed: boolean) => patch({ closed }, CHANGE_TOPIC_FAILED),
  }
}
