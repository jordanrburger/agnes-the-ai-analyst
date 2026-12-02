import { useQuery } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import { toast } from '../../patterns/toast'
import { errorStatus, type ChatApi } from './api'
import { clipExcerpt, reactionKey, type BubbleActionsApi, type BubbleTarget } from './bubbleActions'

const QUICK = ['❤️', '👍', '👎', '😂', '🎉']

interface Overrides {
  chatId: string | null
  values: ReadonlyMap<string, string | null>
  downTurn: string | null
}

const EMPTY: Overrides = { chatId: null, values: new Map(), downTurn: null }

export const useBubbleReactions = ({
  client,
  chatId,
  author,
  enabled,
  onReply,
}: {
  client: ChatApi
  chatId: string | null
  author: string
  enabled: boolean
  onReply: (target: BubbleTarget) => void
}): BubbleActionsApi | null => {
  const query = useQuery({
    queryKey: ['chat', 'reactions', chatId],
    queryFn: () => client.reactions(chatId ?? ''),
    enabled: enabled && chatId !== null,
    retry: false,
    staleTime: 30_000,
  })
  const [state, setState] = useState<Overrides>(EMPTY)
  const current = state.chatId === chatId ? state : { ...EMPTY, chatId }
  const stored = useMemo(
    () =>
      new Map(
        (query.data?.reactions ?? []).map((row) => [
          reactionKey(row.turn_id, row.anchor),
          row.emoji ?? null,
        ]),
      ),
    [query.data],
  )
  const reactionOf = useCallback(
    (turnId: string, anchor: string) => {
      const key = reactionKey(turnId, anchor)
      return current.values.has(key) ? (current.values.get(key) ?? null) : (stored.get(key) ?? null)
    },
    [current.values, stored],
  )
  const put = useCallback(
    (key: string, emoji: string | null, downTurn?: string | null) =>
      setState((prior) => {
        const base = prior.chatId === chatId ? prior : { ...EMPTY, chatId }
        const values = new Map(base.values)
        values.set(key, emoji)
        return { chatId, values, downTurn: downTurn === undefined ? base.downTurn : downTurn }
      }),
    [chatId],
  )
  const react = useCallback(
    (target: BubbleTarget, emoji: string | null) => {
      if (!chatId) return
      const key = reactionKey(target.turnId, target.anchor)
      const before = reactionOf(target.turnId, target.anchor)
      put(key, emoji, emoji === '👎' ? target.turnId : undefined)
      client
        .setReaction(chatId, {
          turnId: target.turnId,
          anchor: target.anchor,
          emoji,
          excerpt: clipExcerpt(target.text),
        })
        .catch((error: unknown) => {
          put(key, before, null)
          toast.error(
            errorStatus(error) === 501
              ? "Reactions aren't available on this instance. Ask your admin."
              : "Couldn't save your reaction. Try again.",
          )
        })
    },
    [chatId, client, put, reactionOf],
  )
  const clearDown = useCallback(
    () => setState((prior) => (prior.chatId === chatId ? { ...prior, downTurn: null } : prior)),
    [chatId],
  )
  const { quick, more } = useMemo(() => {
    const shown = query.data?.quick?.length ? query.data.quick : QUICK
    return {
      quick: shown,
      more: (query.data?.choices ?? []).filter((emoji) => !shown.includes(emoji)),
    }
  }, [query.data])
  return useMemo(
    () =>
      !enabled || chatId === null || query.isError
        ? null
        : {
            canReact: true,
            author,
            quick,
            more,
            reactionOf,
            react,
            reply: onReply,
            downTurn: current.downTurn,
            clearDown,
          },
    [
      enabled,
      chatId,
      query.isError,
      author,
      quick,
      more,
      reactionOf,
      react,
      onReply,
      current.downTurn,
      clearDown,
    ],
  )
}
