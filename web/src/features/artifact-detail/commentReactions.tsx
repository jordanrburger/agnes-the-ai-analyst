import { HeartIcon, ThumbsDownIcon, ThumbsUpIcon } from '@keboola/design/icons'
import { useMutation, useQueryClient, type QueryKey } from '@tanstack/react-query'
import { useCallback, type ReactNode } from 'react'
import type { CommentReactions } from '../../patterns'
import { toast } from '../../patterns/toast'
import { humanError } from '../../api/errorMessages'
import type { components } from '../../api/schema'
import type { CommentThread } from './api'

type Reply = components['schemas']['ArtifactCommentReply']
type Comment = CommentThread | Reply
type ThreadList = { data: CommentThread[] }

export type ReactionKey = 'up' | 'down' | 'heart'
export type ReactionChange = { threadId: string; commentId: string; reaction: ReactionKey | null }

const REACTIONS: { key: ReactionKey; label: string; icon: ReactNode }[] = [
  { key: 'up', label: 'Thumbs up', icon: <ThumbsUpIcon aria-hidden size={14} /> },
  { key: 'down', label: 'Thumbs down', icon: <ThumbsDownIcon aria-hidden size={14} /> },
  { key: 'heart', label: 'Heart', icon: <HeartIcon aria-hidden size={14} /> },
]

function isThreadList(data: unknown): data is ThreadList {
  return typeof data === 'object' && data !== null && 'data' in data && Array.isArray(data.data)
}

function reacted<T extends Comment>(comment: T, reaction: ReactionKey | null): T {
  const before = comment.reactions?.mine ?? null
  const counts = { ...comment.reactions?.counts }
  if (before) counts[before] = Math.max(0, (counts[before] ?? 0) - 1)
  if (reaction) counts[reaction] = (counts[reaction] ?? 0) + 1
  return {
    ...comment,
    reactions: { counts, names: comment.reactions?.names ?? {}, mine: reaction },
  }
}

function withReaction(list: ThreadList, change: ReactionChange): ThreadList {
  return {
    ...list,
    data: list.data.map((t) => {
      if (t.id !== change.threadId) return t
      if (change.commentId === t.id) return reacted(t, change.reaction)
      return {
        ...t,
        replies: (t.replies ?? []).map((r) =>
          r.id === change.commentId ? reacted(r, change.reaction) : r,
        ),
      }
    }),
  }
}

function withThread(list: ThreadList, thread: CommentThread): ThreadList {
  return { ...list, data: list.data.map((t) => (t.id === thread.id ? { ...t, ...thread } : t)) }
}

export function useCommentReactions({
  queryKey,
  send,
  mayReact,
}: {
  queryKey: QueryKey
  send: (change: ReactionChange) => Promise<CommentThread>
  mayReact: boolean
}): (comment: Comment, threadId: string) => CommentReactions {
  const queryClient = useQueryClient()
  const mutationKey = ['comment-reaction', ...queryKey]
  const react = useMutation({
    mutationKey,
    mutationFn: send,
    onMutate: async (change) => {
      await queryClient.cancelQueries({ queryKey })
      const before = queryClient.getQueriesData<unknown>({ queryKey })
      queryClient.setQueriesData<unknown>({ queryKey }, (data: unknown) =>
        isThreadList(data) ? withReaction(data, change) : data,
      )
      return { before }
    },
    onSuccess: (thread) => {
      if (queryClient.isMutating({ mutationKey }) > 1) return
      queryClient.setQueriesData<unknown>({ queryKey }, (data: unknown) =>
        isThreadList(data) ? withThread(data, thread) : data,
      )
    },
    onError: (error, _change, context) => {
      for (const [key, data] of context?.before ?? []) queryClient.setQueryData(key, data)
      toast.error(humanError(error))
    },
    meta: { success: { inPlace: true }, errorShownInline: true },
  })
  const mutate = react.mutate
  return useCallback(
    (comment: Comment, threadId: string): CommentReactions => {
      const mine = comment.reactions?.mine ?? null
      const own = comment.mine === true
      return {
        items: REACTIONS.map((r) => ({
          key: r.key,
          label: r.label,
          icon: r.icon,
          count: comment.reactions?.counts?.[r.key] ?? 0,
          names: comment.reactions?.names?.[r.key] ?? [],
          mine: mine === r.key,
        })),
        onToggle:
          mayReact && !own
            ? (key) => {
                const picked = REACTIONS.find((r) => r.key === key)
                if (!picked) return
                mutate({
                  threadId,
                  commentId: comment.id,
                  reaction: picked.key === mine ? null : picked.key,
                })
              }
            : undefined,
        readOnlyReason: own
          ? 'You can’t react to your own comment'
          : 'Only people who can comment here can react',
      }
    },
    [mayReact, mutate],
  )
}
