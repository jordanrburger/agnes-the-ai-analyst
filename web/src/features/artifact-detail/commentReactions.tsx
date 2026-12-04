import { HeartIcon, ThumbsDownIcon, ThumbsUpIcon } from '@keboola/design/icons'
import { useMutation, useQueryClient, type QueryKey } from '@tanstack/react-query'
import { useCallback, type ReactNode } from 'react'
import type { CommentReactions } from '../../patterns'
import { toast } from '../../patterns/toast'
import { humanError } from '../../api/errorMessages'
import type { components } from '../../api/schema'
import { VIEWER_KEYS } from '../artifact-viewer/api'
import type { CommentThread } from './api'

type Reply = components['schemas']['ArtifactCommentReply']
type Comment = CommentThread | Reply
type ThreadList = { data: CommentThread[] }

export type ReactionKey = 'up' | 'down' | 'heart'
export type ReactionChange = { threadId: string; commentId: string; reaction: ReactionKey | null }
type QueuedChange = ReactionChange & { before: ReactionKey | null }

const REACTIONS: { key: ReactionKey; label: string; icon: ReactNode; tone: 'warn' | 'danger' }[] = [
  { key: 'up', label: 'Thumbs up', icon: <ThumbsUpIcon aria-hidden size={14} />, tone: 'warn' },
  {
    key: 'down',
    label: 'Thumbs down',
    icon: <ThumbsDownIcon aria-hidden size={14} />,
    tone: 'warn',
  },
  { key: 'heart', label: 'Heart', icon: <HeartIcon aria-hidden size={14} />, tone: 'danger' },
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

function withReaction(
  list: ThreadList,
  change: ReactionChange,
  onlyIf?: ReactionKey | null,
): ThreadList {
  const apply = <T extends Comment>(comment: T): T =>
    onlyIf !== undefined && (comment.reactions?.mine ?? null) !== onlyIf
      ? comment
      : reacted(comment, change.reaction)
  return {
    ...list,
    data: list.data.map((t) => {
      if (t.id !== change.threadId) return t
      if (change.commentId === t.id) return apply(t)
      return {
        ...t,
        replies: (t.replies ?? []).map((r) => (r.id === change.commentId ? apply(r) : r)),
      }
    }),
  }
}

function withThread(list: ThreadList, thread: CommentThread): ThreadList {
  return { ...list, data: list.data.map((t) => (t.id === thread.id ? { ...t, ...thread } : t)) }
}

export function commentListKeys(artifactId: string): QueryKey[] {
  return [['artifact-detail', artifactId, 'comments'], VIEWER_KEYS.threads(artifactId)]
}

export function useCommentReactions({
  artifactId,
  send,
  mayReact,
  trashed = false,
}: {
  artifactId: string
  send: (change: ReactionChange) => Promise<CommentThread>
  mayReact: boolean
  trashed?: boolean
}): (comment: Comment, threadId: string) => CommentReactions {
  const queryClient = useQueryClient()
  const mutationKey = ['comment-reaction', artifactId]
  const families = commentListKeys(artifactId)
  const react = useMutation({
    mutationKey,
    scope: { id: `comment-reaction:${artifactId}` },
    mutationFn: (change: QueuedChange) =>
      send({ threadId: change.threadId, commentId: change.commentId, reaction: change.reaction }),
    onMutate: async (change) => {
      for (const queryKey of families) {
        await queryClient.cancelQueries({ queryKey })
        queryClient.setQueriesData<unknown>({ queryKey }, (data: unknown) =>
          isThreadList(data) ? withReaction(data, change) : data,
        )
      }
    },
    onSuccess: (thread) => {
      if (queryClient.isMutating({ mutationKey }) > 1) return
      for (const queryKey of families)
        queryClient.setQueriesData<unknown>({ queryKey }, (data: unknown) =>
          isThreadList(data) ? withThread(data, thread) : data,
        )
    },
    onError: (error, change) => {
      toast.error(humanError(error))
      for (const queryKey of families)
        queryClient.setQueriesData<unknown>({ queryKey }, (data: unknown) =>
          isThreadList(data)
            ? withReaction(data, { ...change, reaction: change.before }, change.reaction)
            : data,
        )
    },
    onSettled: () => {
      if (queryClient.isMutating({ mutationKey }) > 1) return
      for (const queryKey of families) void queryClient.invalidateQueries({ queryKey })
    },
    meta: { success: { inPlace: true }, errorShownInline: true },
  })
  const mutate = react.mutate
  return useCallback(
    (comment: Comment, threadId: string): CommentReactions => {
      const mine = comment.reactions?.mine ?? null
      const own = comment.mine === true
      const canSet = !trashed && mayReact && !own
      const takeBackOnly = !trashed && !canSet && mine !== null
      return {
        items: REACTIONS.map((r) => ({
          key: r.key,
          label: r.label,
          icon: r.icon,
          tone: r.tone,
          count: comment.reactions?.counts?.[r.key] ?? 0,
          names: comment.reactions?.names?.[r.key] ?? [],
          mine: mine === r.key,
          locked: takeBackOnly && r.key !== mine,
        })),
        onToggle:
          canSet || takeBackOnly
            ? (key) => {
                const picked = REACTIONS.find((r) => r.key === key)
                if (!picked) return
                mutate({
                  threadId,
                  commentId: comment.id,
                  reaction: canSet && picked.key !== mine ? picked.key : null,
                  before: mine,
                })
              }
            : undefined,
        readOnlyReason: trashed
          ? 'This artifact is in the trash, so its Reactions can’t change'
          : own
            ? 'You can’t react to your own comment'
            : 'Only people who can comment here can react',
      }
    },
    [mayReact, trashed, mutate],
  )
}
