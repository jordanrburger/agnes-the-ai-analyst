import { Button, FormGroup, Label, Select, TextInput, Textarea } from '@keboola/design'
import { HeartIcon, ThumbsDownIcon, ThumbsUpIcon } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouteContext } from '@tanstack/react-router'
import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type Dispatch,
  type ReactNode,
  type SetStateAction,
} from 'react'
import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import {
  type CommentReactions,
  CommentThread,
  ConfirmAction,
  copyText,
  DialogShell,
  type Facet,
  type FacetSelection,
  Note,
  type OverflowMenuItem,
  PanelFilter,
  StateView,
  relativeAgo,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { VIEWER_KEYS } from './api'
import { reviewHref } from './arrival'
import { languageName } from './bridge'
import { humanError, placeErrors } from '../../api/errorMessages'
import { unwrap } from '../../api/errors'
import { guestDiscussionNote, originallyLabel } from '../artifact-detail/comments'
import { AddImageButton, useCommentImages } from '../artifact-detail/CommentImageDrop'
import { CommentText } from '../artifact-detail/CommentText'

type Thread = components['schemas']['ArtifactCommentThread']
type Reply = components['schemas']['ArtifactCommentReply']
type Comments = components['schemas']['ArtifactCommentsResponse']
type ReactionKey = 'up' | 'down' | 'heart'
type ReactionChange = { threadId: string; commentId: string; reaction: ReactionKey | null }

const REACTIONS: { key: ReactionKey; label: string; icon: ReactNode }[] = [
  { key: 'up', label: 'Thumbs up', icon: <ThumbsUpIcon size={14} /> },
  { key: 'down', label: 'Thumbs down', icon: <ThumbsDownIcon size={14} /> },
  { key: 'heart', label: 'Heart', icon: <HeartIcon size={14} /> },
]

function reacted(comment: Thread | Reply, reaction: ReactionKey | null): Thread | Reply {
  const before = comment.reactions?.mine ?? null
  const counts = { ...comment.reactions?.counts }
  if (before) counts[before] = Math.max(0, (counts[before] ?? 0) - 1)
  if (reaction) counts[reaction] = (counts[reaction] ?? 0) + 1
  return {
    ...comment,
    reactions: { counts, names: comment.reactions?.names ?? {}, mine: reaction },
  }
}

function withReaction(data: Comments, change: ReactionChange): Comments {
  return {
    ...data,
    data: data.data.map((t) => {
      if (t.id !== change.threadId) return t
      if (change.commentId === t.id) return reacted(t, change.reaction) as Thread
      return {
        ...t,
        replies: (t.replies ?? []).map((r) =>
          r.id === change.commentId ? (reacted(r, change.reaction) as Reply) : r,
        ),
      }
    }),
  }
}
type Filter = 'open' | 'addressed' | 'dismissed' | 'all'
type Status = Exclude<Filter, 'all'>
type Order = 'document' | 'newest' | 'oldest'

function translatedLabel(lang: string | null): string | null {
  return lang ? `on the ${languageName(lang)} version` : null
}

export interface Passage {
  exact: string
  prefix: string
  suffix: string
}

const STATUSES: Status[] = ['open', 'addressed', 'dismissed']
const STATUS_WORDS: Record<Status, string> = {
  open: 'Open',
  addressed: 'Resolved',
  dismissed: 'Dismissed',
}
const TIME_ORDERS = [
  { value: 'newest', label: 'Newest first' },
  { value: 'oldest', label: 'Oldest first' },
]
const ALL_ORDERS = [{ value: 'document', label: 'In document order' }, ...TIME_ORDERS]
const OPEN_ONLY: FacetSelection = { status: ['open'] }

function threadStatus(t: Thread): Status {
  return t.status === 'addressed' || t.status === 'dismissed' ? t.status : 'open'
}

const STATUS_FACETS: Facet<Thread>[] = [
  {
    key: 'status',
    label: 'Status',
    single: true,
    options: STATUSES,
    order: STATUSES,
    values: (t) => [threadStatus(t)],
    display: (v) => STATUS_WORDS[v as Status] ?? v,
  },
]

type Person = { author_name?: string | null; author_user_id?: string | null }

function personName(p: Person): string {
  return (p.author_name ?? '').trim() || 'A reader'
}

function personKey(p: Person): string {
  return p.author_user_id ? `u:${p.author_user_id}` : `n:${personName(p)}`
}

function participants(t: Thread): string[] {
  return [...new Set([t, ...(t.replies ?? [])].map(personKey))]
}

function peopleNames(threads: Thread[]): Map<string, string> {
  const names = new Map<string, string>()
  for (const t of threads)
    for (const p of [t, ...(t.replies ?? [])]) names.set(personKey(p), personName(p))
  return names
}

function facetsFor(threads: Thread[]): Facet<Thread>[] {
  const names = peopleNames(threads)
  return [
    ...STATUS_FACETS,
    {
      key: 'people',
      label: 'People',
      multi: true,
      values: participants,
      display: (v) => names.get(v) ?? v,
    },
  ]
}

function samePassage(a: Passage | null, b: Passage | null): boolean {
  return !!a && !!b && a.exact === b.exact && a.prefix === b.prefix && a.suffix === b.suffix
}

export function commentsApi(api: ApiClient, id: string) {
  const path = { artifact_id: id }
  return {
    list: async (status: Filter, allPages = false) => {
      return unwrap<Comments>(
        api.GET('/api/artifacts/{artifact_id}/comments', {
          params: {
            path,
            query: {
              ...(status === 'all' ? {} : { status }),
              ...(allPages ? { all_pages: true } : {}),
            },
          },
        } as never),
      )
    },
    setStatus: async (threadId: string, body: Record<string, unknown>) => {
      const { error, response } = await api.PATCH(
        '/api/artifacts/{artifact_id}/comments/{thread_id}',
        { params: { path: { ...path, thread_id: threadId } }, body } as never,
      )
      if (error || !response.ok)
        throw new Error(detailText(error) ?? 'The comment couldn’t be updated.')
    },
    remove: async (threadId: string) => {
      const { error, response } = await api.DELETE(
        '/api/artifacts/{artifact_id}/comments/{thread_id}',
        { params: { path: { ...path, thread_id: threadId } } } as never,
      )
      if (error || !response.ok)
        throw new Error(detailText(error) ?? 'The comment couldn’t be deleted.')
    },
    reply: async (threadId: string, body: string) => {
      const { error, response } = await api.POST(
        '/api/artifacts/{artifact_id}/comments/{thread_id}/replies',
        { params: { path: { ...path, thread_id: threadId } }, body: { body } } as never,
      )
      if (error || !response.ok)
        throw new Error(detailText(error) ?? 'The reply couldn’t be posted.')
    },
    react: (change: ReactionChange) =>
      unwrap<Thread>(
        api.PUT('/api/artifacts/{artifact_id}/comments/{thread_id}/reactions', {
          params: { path: { ...path, thread_id: change.threadId } },
          body: { comment_id: change.commentId, reaction: change.reaction },
        } as never),
      ),
    post: async (body: {
      body: string
      title?: string
      selector?: Passage
      version?: number
      page_id?: string
    }) => {
      const { error, response } = await api.POST('/api/artifacts/{artifact_id}/comments', {
        params: { path },
        body,
      } as never)
      if (error || !response.ok)
        throw new Error(detailText(error) ?? 'The comment couldn’t be posted.')
    },
  }
}

export function commentsQuery(api: ApiClient, id: string, allPages: boolean) {
  return {
    queryKey: [...VIEWER_KEYS.threads(id), 'panel', 'all', allPages] as const,
    queryFn: () => commentsApi(api, id).list('all', allPages),
  }
}

const UNPUBLISHED_QUOTE =
  'This exact text isn’t in the published version, so a comment can’t point at it. Select a shorter passage or comment on the whole page. If you just edited it, publish first.'

function detailText(error: unknown): string | null {
  const detail = (error as { detail?: unknown } | undefined)?.detail
  const text =
    typeof detail === 'string'
      ? detail
      : detail && typeof detail === 'object' && 'message' in detail
        ? String((detail as { message: unknown }).message)
        : null
  return text && /quote does not occur/.test(text) ? UNPUBLISHED_QUOTE : text
}

export interface CommentsContext {
  api: ApiClient
  id: string
  manage: boolean
  versions: number[]
  head: number | null
  reviewUrl: string | null
  foldUrl: string | null
  onShowVersion?: (n: number) => void
  onShowPassage?: (t: Thread) => void
  translatedFrom?: (t: Thread) => string | null
  onOpenPage?: (pageId: string) => void
  onDeleted?: (t: Thread) => void
  extraActions?: (t: Thread) => ReactNode
  emptyHint?: string
  pages?: Readonly<Record<string, string>>
  allPages?: boolean
  pagesPending?: boolean
  imagesEnabled?: boolean
}

const UPLOAD_WAIT = 'Wait for the image to finish uploading.'

function useComposerImages(
  artifactId: string,
  fieldId: string,
  setBody: Dispatch<SetStateAction<string>>,
  busy: string | null,
) {
  const csrfToken = useRouteContext({ from: '__root__' }).bootstrap.csrf_token
  return useCommentImages({ artifactId, csrfToken, fieldId, setBody, busy })
}

type Pending = { thread: Thread; kind: 'dismiss' | 'withdraw' | 'address' | 'delete' } | null

export function useComments(ctx: CommentsContext) {
  const [selection, setSelection] = useState<FacetSelection>(OPEN_ONLY)
  const [places, setPlaces] = useState<string[] | null>(null)
  const [chosenOrder, setOrder] = useState<Order>('document')
  const defaultOrder: Order = places ? 'document' : 'newest'
  const order: Order = chosenOrder === 'document' && !places ? 'newest' : chosenOrder
  const [draft, setDraft] = useState('')
  const [title, setTitle] = useState('')
  const [offer, setOffer] = useState<Passage | null>(null)
  const client = commentsApi(ctx.api, ctx.id)
  const queryClient = useQueryClient()
  const allPages = ctx.allPages ?? Object.keys(ctx.pages ?? {}).length > 0
  const query = useQuery({
    ...commentsQuery(ctx.api, ctx.id, allPages),
    enabled: !!ctx.id && (ctx.allPages !== undefined || !ctx.pagesPending),
  })
  const counts = query.data?.counts
  const threads = useMemo(() => query.data?.data ?? [], [query.data])
  const visible = useMemo(() => {
    const statuses = selection.status ?? []
    const people = selection.people ?? []
    const rows = threads.filter(
      (t) =>
        (statuses.length === 0 || statuses.includes(threadStatus(t))) &&
        (people.length === 0 || participants(t).some((n) => people.includes(n))),
    )
    const at = (t: Thread) => (t.created_at ? Date.parse(String(t.created_at)) || 0 : 0)
    if (order !== 'document' || !places)
      return [...rows].sort((a, b) => (order === 'newest' ? at(b) - at(a) : at(a) - at(b)))
    const spot = new Map(places.map((id, i) => [id, i]))
    const group = (t: Thread) => (t.kind === 'document' ? 0 : spot.has(t.id) ? 1 : 2)
    return [...rows].sort(
      (a, b) =>
        group(a) - group(b) || (spot.get(a.id) ?? 0) - (spot.get(b.id) ?? 0) || at(b) - at(a),
    )
  }, [threads, selection, order, places])
  const statusPick = selection.status?.length === 1 ? (selection.status[0] as Status) : null
  const filter: Filter = statusPick ?? 'all'
  const showOpen = () =>
    setSelection((now) =>
      now.status?.length && !now.status.includes('open') ? { ...now, status: ['open'] } : now,
    )
  const showAll = useCallback(() => setSelection({}), [])
  const refresh = () => queryClient.invalidateQueries({ queryKey: VIEWER_KEYS.threads(ctx.id) })
  const status = useMutation({
    mutationFn: (v: { thread: Thread; body: Record<string, unknown>; done: string }) =>
      client.setStatus(v.thread.id, v.body),
    onSuccess: (_r, v) => {
      toast.success(v.done)
      setPending(null)
      void refresh()
    },
    meta: { errorShownInline: true },
    onError: (e) => toast.error(humanError(e)),
  })
  const remove = useMutation({
    mutationFn: (thread: Thread) => client.remove(thread.id),
    onSuccess: (_r, thread) => {
      toast.success('Comment deleted')
      setPending(null)
      setPassage(null)
      setActive((now) => (now === thread.id ? null : now))
      ctx.onDeleted?.(thread)
      void refresh()
    },
    meta: { errorShownInline: true },
    onError: (e) => toast.error(humanError(e)),
  })
  const panelKey = commentsQuery(ctx.api, ctx.id, allPages).queryKey
  const reactionKey = ['comment-reaction', ctx.id] as const
  const react = useMutation({
    mutationKey: reactionKey,
    mutationFn: (change: ReactionChange) => client.react(change),
    onMutate: async (change) => {
      await queryClient.cancelQueries({ queryKey: panelKey })
      const before = queryClient.getQueryData<Comments>(panelKey)
      if (before) queryClient.setQueryData<Comments>(panelKey, withReaction(before, change))
      return { before }
    },
    onSuccess: (thread) => {
      if (queryClient.isMutating({ mutationKey: reactionKey }) > 1) return
      queryClient.setQueryData<Comments>(panelKey, (now) =>
        now
          ? { ...now, data: now.data.map((t) => (t.id === thread.id ? { ...t, ...thread } : t)) }
          : now,
      )
    },
    onError: (e, _change, context) => {
      if (context?.before) queryClient.setQueryData(panelKey, context.before)
      toast.error(humanError(e))
    },
    meta: { success: { inPlace: true }, errorShownInline: true },
  })
  const [pending, setPending] = useState<Pending>(null)
  const [active, setActive] = useState<string | null>(null)
  const [reveal, setReveal] = useState<string | null>(null)
  const focus = useCallback((id: string) => {
    setActive(id)
    setReveal(id)
  }, [])
  const [passage, setPassageNow] = useState<Passage | null>(null)
  const [focusTick, setFocusTick] = useState(0)
  const setPassage = useCallback((next: Passage | null) => {
    setFocusTick((n) => n + 1)
    setPassageNow(next)
  }, [])
  const select = (next: Passage) => {
    if (!draft.trim() && !title.trim()) {
      setPassage(next)
      setOffer(null)
    } else setOffer(samePassage(next, passage) ? null : next)
  }
  return {
    passage,
    focusTick,
    setPassage,
    select,
    offer,
    setOffer,
    draft,
    setDraft,
    title,
    setTitle,
    filter,
    selection,
    setSelection,
    order,
    setOrder,
    places,
    setPlaces,
    defaultOrder,
    showOpen,
    showAll,
    threads,
    visible,
    query,
    counts,
    status,
    remove,
    react,
    pending,
    setPending,
    refresh,
    client,
    active,
    setActive,
    focus,
    reveal,
    setReveal,
  }
}

export const threadDomId = (id: string) => `comment-thread-${id}`

function bringIntoView(node: HTMLElement) {
  let box: HTMLElement | null = node.parentElement
  while (box && !/(auto|scroll)/.test(getComputedStyle(box).overflowY)) box = box.parentElement
  const edges = box ? box.getBoundingClientRect() : { top: 0, bottom: window.innerHeight }
  const card = node.getBoundingClientRect()
  if (card.top >= edges.top && card.bottom <= edges.bottom) return
  const tall = card.height > edges.bottom - edges.top
  const calm = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  node.scrollIntoView({ block: tall ? 'start' : 'center', behavior: calm ? 'auto' : 'smooth' })
}

export type CommentsState = ReturnType<typeof useComments>

export function CommentsBody({
  ctx,
  state,
  composer,
}: {
  ctx: CommentsContext
  state: CommentsState
  composer?: ReactNode
}) {
  const { query, filter, remove, threads, visible, selection, reveal, setReveal, showAll, places } =
    state
  const unsorted = useRef<string | null>(null)
  const loading = query.isPending || !!ctx.pagesPending
  useEffect(() => {
    if (!reveal || loading) return
    if (!visible.some((t) => t.id === reveal)) {
      if (threads.some((t) => t.id === reveal)) showAll()
      return
    }
    const node = document.getElementById(threadDomId(reveal))
    if (!node) return
    setReveal(null)
    unsorted.current = places ? null : reveal
    bringIntoView(node)
  }, [reveal, loading, visible, threads, showAll, setReveal, places])
  useEffect(() => {
    const id = unsorted.current
    if (!places || !id) return
    unsorted.current = null
    const node = document.getElementById(threadDomId(id))
    if (node) bringIntoView(node)
  }, [places])
  const data = query.data
  const scopeOwn = data?.scope === 'own'
  const facets = useMemo(() => facetsFor(threads), [threads])
  const ownNote = scopeOwn ? ' You see only your own comments; editors see all of them.' : ''
  const openOnly =
    filter === 'open' && !(selection.people ?? []).length && (selection.status ?? []).length === 1
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {composer}
      {threads.length > 0 && (
        <PanelFilter
          filter={{
            label: 'Filter comments',
            facets,
            rows: threads,
            selection,
            onChange: state.setSelection,
          }}
          display={{
            ordering: {
              items: state.defaultOrder === 'document' ? ALL_ORDERS : TIME_ORDERS,
              value: state.order,
              onChange: (next) =>
                state.setOrder(next === 'oldest' || next === 'newest' ? next : 'document'),
            },
            changed: state.order !== state.defaultOrder,
            onReset: () => state.setOrder(state.defaultOrder),
          }}
        />
      )}
      {loading ? (
        <StateView state="loading" message="Loading comments…" />
      ) : query.isError ? (
        <StateView
          state="failed"
          message="Comments couldn’t be loaded."
          action={
            <Button variant="secondary" size="small" onClick={() => void query.refetch()}>
              Try again
            </Button>
          }
        />
      ) : threads.length === 0 ? (
        <StateView
          state="empty"
          title="No comments yet"
          message={`${data?.may_comment ? (ctx.emptyHint ?? commentHint()) : ''}${ownNote}`}
        />
      ) : visible.length === 0 ? (
        <StateView
          state="empty"
          title={openOnly ? 'No open comments' : 'No comments match these filters'}
          message={ownNote.trim() || undefined}
          action={
            <Button variant="secondary" size="small" onClick={state.showAll}>
              {openOnly ? 'Show all comments' : 'Clear filters'}
            </Button>
          }
        />
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-2">
          {visible.map((t) => (
            <CommentRow key={t.id} t={t} ctx={ctx} state={state} />
          ))}
        </div>
      )}
      {state.pending?.kind === 'address' && (
        <AddressDialog ctx={ctx} state={state} thread={state.pending.thread} />
      )}
      {state.pending?.kind === 'delete' && (
        <ConfirmAction
          open
          title="Delete this comment?"
          body="This is permanent."
          confirmLabel="Delete"
          busy={remove.isPending}
          onCancel={() => state.setPending(null)}
          onConfirm={() => state.pending && remove.mutate(state.pending.thread)}
        />
      )}
      {state.pending && state.pending.kind !== 'address' && state.pending.kind !== 'delete' && (
        <ConfirmAction
          open
          title={
            state.pending.kind === 'dismiss' ? 'Dismiss this comment?' : 'Withdraw your comment?'
          }
          body={
            state.pending.kind === 'dismiss'
              ? 'It stays in the list as dismissed; its author can see that.'
              : 'Editors stop treating it as open. It stays in the list as withdrawn, so the discussion keeps its history. Delete removes it for good.'
          }
          confirmLabel={state.pending.kind === 'dismiss' ? 'Dismiss' : 'Withdraw'}
          busy={state.status.isPending}
          tone="primary"
          onCancel={() => state.setPending(null)}
          onConfirm={() =>
            state.pending &&
            state.status.mutate({
              thread: state.pending.thread,
              body: { status: 'dismissed' },
              done: state.pending.kind === 'dismiss' ? 'Comment dismissed' : 'Comment withdrawn',
            })
          }
        />
      )}
    </div>
  )
}

function statusText(t: Thread): string | null {
  if (t.status === 'addressed') return `Resolved in v${t.addressed_in_version ?? '?'}`
  if (t.status === 'dismissed')
    return t.status_by && t.status_by === t.author_user_id ? 'Withdrawn' : 'Dismissed'
  return null
}

export function commentHint(touch = isTouchScreen()): string {
  return touch
    ? 'Long-press text in the page to comment on it, or write a comment above.'
    : 'Select text in the page to comment on it, or write a comment above.'
}

function isTouchScreen(): boolean {
  return (
    typeof window !== 'undefined' &&
    window.matchMedia?.('(hover: none) and (pointer: coarse)').matches === true
  )
}

function quoteOf(t: Thread): string | undefined {
  if (t.kind === 'document') return undefined
  const exact = String((t.selector as { exact?: string } | null)?.exact ?? '').trim()
  return exact || undefined
}

function bodyOf(t: Thread): string {
  const body = (t.body ?? '').trim()
  return t.kind === 'document' && t.title ? `**${t.title}**\n\n${body}` : body
}

function ReplyBox({
  t,
  ctx,
  state,
  onDone,
}: {
  t: Thread
  ctx: CommentsContext
  state: CommentsState
  onDone: () => void
}) {
  const id = useId()
  const [text, setText] = useState('')
  const withImages = ctx.imagesEnabled === true
  const send = useMutation({
    mutationFn: () => state.client.reply(t.id, text.trim()),
    meta: { errorShownInline: true, success: { inPlace: true } },
    onSuccess: () => {
      setText('')
      onDone()
      void state.refresh()
    },
  })
  const images = useComposerImages(
    ctx.id,
    id,
    setText,
    send.isPending ? 'Wait until the reply is posted, then add the image.' : null,
  )
  return (
    <div className="tw:flex tw:flex-col tw:gap-2" {...(withImages ? images.form : {})}>
      <Label htmlFor={id} className="tw:sr-only">
        Reply to {t.author_name || 'this comment'}
      </Label>
      <Textarea
        id={id}
        autoFocus
        minRows={2}
        value={text}
        placeholder="Reply…"
        onValueChange={setText}
        onKeyDown={(event) => {
          if (
            event.key === 'Enter' &&
            (event.metaKey || event.ctrlKey) &&
            text.trim() &&
            !images.uploading
          )
            send.mutate()
        }}
      />
      {guestDiscussionNote(state.query.data?.guest_visibility) && (
        <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
          {guestDiscussionNote(state.query.data?.guest_visibility)}
        </p>
      )}
      {withImages && images.problem && <Note tone="danger">{images.problem}</Note>}
      {send.error && (
        <Note tone="danger">
          {send.error instanceof Error ? humanError(send.error) : 'The reply couldn’t be posted.'}
        </Note>
      )}
      <div className="tw:flex tw:justify-end tw:gap-2">
        {withImages && (
          <AddImageButton
            size="small"
            disabledReason={send.isPending ? 'Sending the reply.' : undefined}
            onFiles={images.add}
          />
        )}
        <Button variant="invisible" size="small" disabled={send.isPending} onClick={onDone}>
          Cancel
        </Button>
        <Button
          size="small"
          disabled={send.isPending}
          disabledReason={
            images.uploading ? UPLOAD_WAIT : text.trim() ? undefined : 'Write a reply first.'
          }
          onClick={() => send.mutate()}
        >
          {send.isPending ? 'Sending…' : 'Reply'}
        </Button>
      </div>
    </div>
  )
}

function reactionsOf(
  comment: Thread | Reply,
  threadId: string,
  state: CommentsState,
  mayReact: boolean,
): CommentReactions {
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
        ? (key) =>
            state.react.mutate({
              threadId,
              commentId: comment.id,
              reaction: key === mine ? null : (key as ReactionKey),
            })
        : undefined,
    readOnlyReason: own
      ? 'You can’t react to your own comment'
      : 'Only people who can comment here can react',
  }
}

function CommentRow({ t, ctx, state }: { t: Thread; ctx: CommentsContext; state: CommentsState }) {
  const [replying, setReplying] = useState(false)
  const passage = t.kind !== 'document'
  const lead = ctx.head ?? ctx.versions[0] ?? null
  const open = t.status === 'open'
  const items: OverflowMenuItem[] = []
  const showVersion = ctx.onShowVersion
  if (showVersion && passage && t.version_number && t.version_number !== ctx.head)
    items.push({
      label: `Show v${t.version_number}`,
      onSelect: () => showVersion(t.version_number!),
    })
  const pageThread = !!t.page_id && !!ctx.pages?.[t.page_id]
  if (passage && (t.url || ctx.reviewUrl))
    items.push({
      label: 'Open on the page',
      href:
        t.url && (pageThread || !ctx.reviewUrl)
          ? t.url
          : reviewHref(ctx.reviewUrl!, t.version_number),
      external: true,
    })
  if (t.url)
    items.push({
      label: 'Copy link',
      onSelect: () => void copyText(t.url!, { copied: 'Link copied' }),
    })
  if (ctx.manage && open) {
    if (ctx.foldUrl)
      items.push({
        label: 'Incorporate into a new version',
        href: `${ctx.foldUrl}&comment=${encodeURIComponent(t.id)}`,
        separator: items.length > 0,
      })
    if (ctx.versions.length > 1)
      items.push({
        label: 'Resolve in another version…',
        onSelect: () => state.setPending({ thread: t, kind: 'address' }),
      })
    items.push({
      label: 'Dismiss',
      onSelect: () => state.setPending({ thread: t, kind: 'dismiss' }),
    })
  }
  if (ctx.manage && !open)
    items.push({
      label: 'Reopen',
      separator: items.length > 0,
      onSelect: () =>
        state.status.mutate({ thread: t, body: { status: 'open' }, done: 'Comment reopened' }),
    })
  if (!ctx.manage && t.mine && open)
    items.push({
      label: 'Withdraw…',
      separator: items.length > 0,
      onSelect: () => state.setPending({ thread: t, kind: 'withdraw' }),
    })
  if (ctx.manage || t.mine)
    items.push({
      label: 'Delete…',
      danger: true,
      separator: items.length > 0,
      onSelect: () => state.setPending({ thread: t, kind: 'delete' }),
    })
  const isActive = state.active === t.id
  const subPage = t.page_id ? (ctx.pages?.[t.page_id] ?? null) : null
  const mayReply = state.query.data?.may_comment !== false
  return (
    <CommentThread
      id={threadDomId(t.id)}
      author={{ name: t.author_name || 'A reader' }}
      when={t.created_at ? relativeAgo(String(t.created_at)) : undefined}
      meta={[
        subPage ? `on ${subPage}` : null,
        t.version_number ? `v${t.version_number}` : null,
        passage ? null : 'whole page',
        originallyLabel(t),
        translatedLabel(ctx.translatedFrom?.(t) ?? null),
      ]
        .filter(Boolean)
        .join(' · ')}
      quote={quoteOf(t)}
      onShowQuote={
        passage && subPage && t.page_id && ctx.onOpenPage
          ? () => ctx.onOpenPage?.(t.page_id!)
          : passage && !subPage && ctx.onShowPassage
            ? () => ctx.onShowPassage?.(t)
            : undefined
      }
      body={<CommentText source={bodyOf(t)} artifactId={ctx.id} threadId={t.id} />}
      reactions={reactionsOf(t, t.id, state, mayReply)}
      replies={(t.replies ?? []).map((r) => ({
        id: r.id,
        author: { name: r.author_name || 'A reader' },
        when: r.created_at ? relativeAgo(String(r.created_at)) : undefined,
        body: <CommentText source={(r.body ?? '').trim()} artifactId={ctx.id} threadId={t.id} />,
        reactions: reactionsOf(r, t.id, state, mayReply),
      }))}
      status={
        [
          [statusText(t), t.status_note?.trim() || null].filter(Boolean).join(': ') || null,
          t.anchor_stale ? 'The text changed since this comment.' : null,
        ]
          .filter(Boolean)
          .join(' · ') || undefined
      }
      muted={!open}
      active={isActive}
      onActivate={() => {
        state.setActive(t.id)
        if (passage && !subPage) ctx.onShowPassage?.(t)
      }}
      menu={items}
      composer={
        replying ? (
          <ReplyBox t={t} ctx={ctx} state={state} onDone={() => setReplying(false)} />
        ) : undefined
      }
      actions={
        replying ||
        (!mayReply &&
          !(ctx.manage && open && lead !== null) &&
          !(open && ctx.extraActions)) ? undefined : (
          <>
            {mayReply && (
              <Button variant="invisible" size="small" onClick={() => setReplying(true)}>
                Reply
              </Button>
            )}
            {ctx.manage && open && lead !== null && (
              <Button
                variant="invisible"
                size="small"
                disabled={state.status.isPending}
                onClick={() =>
                  state.status.mutate({
                    thread: t,
                    body: { status: 'addressed', addressed_in_version: lead },
                    done: 'Resolved',
                  })
                }
              >
                Resolve
              </Button>
            )}
            {open && ctx.extraActions?.(t)}
          </>
        )
      }
    />
  )
}

function AddressDialog({
  ctx,
  state,
  thread,
}: {
  ctx: CommentsContext
  state: CommentsState
  thread: Thread
}) {
  const id = useId()
  const [version, setVersion] = useState(String(ctx.head ?? ctx.versions[0] ?? ''))
  return (
    <DialogShell
      open
      title="Resolved in which version?"
      onDismiss={() => state.setPending(null)}
      initialFocusId={id}
      actions={
        <>
          <Button variant="invisible" onClick={() => state.setPending(null)}>
            Cancel
          </Button>
          <Button
            disabled={state.status.isPending}
            onClick={() =>
              state.status.mutate({
                thread,
                body: { status: 'addressed', addressed_in_version: Number(version) },
                done: `Resolved in v${version}`,
              })
            }
          >
            Resolve
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor={id}>Version that resolves it</Label>
        <Select
          id={id}
          items={ctx.versions.map((n) => ({ value: String(n), label: `v${n}` }))}
          value={version}
          onValueChange={setVersion}
        />
      </FormGroup>
    </DialogShell>
  )
}

export function CommentComposer({
  state,
  head,
  showing,
  trashed,
  page,
  artifactId,
  imagesEnabled = false,
  owner = null,
}: {
  state: CommentsState
  head: number | null
  showing: number | null
  trashed: boolean
  page?: { id: string; title: string; version?: number | null } | null
  artifactId?: string
  imagesEnabled?: boolean
  owner?: string | null
}) {
  const titleId = useId()
  const bodyId = useId()
  const title = state.title
  const setTitle = state.setTitle
  const body = state.draft
  const setBody = state.setDraft
  const withImages = imagesEnabled && !!artifactId
  const [open, setOpen] = useState(false)
  const passage = state.passage
  const post = useMutation({
    mutationFn: () =>
      state.client.post(
        passage
          ? page
            ? {
                body,
                selector: passage,
                page_id: page.id,
                ...(page.version ? { version: page.version } : {}),
              }
            : { body, selector: passage, ...(showing ? { version: showing } : {}) }
          : {
              body,
              ...(title.trim() ? { title: title.trim() } : {}),
              ...(page ? { page_id: page.id } : {}),
            },
      ),
    meta: { errorShownInline: true, success: { inPlace: true } },
    onSuccess: () => {
      setTitle('')
      setBody('')
      setOpen(false)
      state.setPassage(null)
      state.setOffer(null)
      state.showOpen()
      void state.refresh()
    },
  })
  const images = useComposerImages(
    artifactId ?? '',
    bodyId,
    setBody,
    post.isPending ? 'Wait until the comment is posted, then add the image.' : null,
  )
  const server = placeErrors(post.error, { title: [], body: [] })
  const root = useToastClearance()
  const submit = () => {
    if (body.trim() && !images.uploading && !post.isPending) post.mutate()
  }
  if (trashed)
    return <StateView state="empty" message="It’s in the trash and takes no new comments." />
  if (state.query.data && !state.query.data.may_comment)
    return <StateView state="empty" message="You can read comments here but not write them." />
  const expanded = open || body.trim() !== '' || title.trim() !== '' || passage !== null
  const whole = page ? `Comment on ${page.title || 'this page'}` : 'Comment on the whole page'
  const label = passage ? 'Comment on the selected passage' : whole
  return (
    <div ref={root} className="tw:flex tw:flex-col tw:gap-2" {...(withImages ? images.form : {})}>
      {passage && (
        <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            On “{passage.exact.length > 160 ? `${passage.exact.slice(0, 160)}…` : passage.exact}”
          </p>
          <Button variant="invisible" size="small" onClick={() => state.setPassage(null)}>
            Comment on the whole page instead
          </Button>
        </div>
      )}
      {state.offer && (
        <Note
          tone="neutral"
          actions={[
            {
              label: 'Move it there',
              onClick: () => {
                state.setPassage(state.offer)
                state.setOffer(null)
              },
            },
          ]}
          onDismiss={() => state.setOffer(null)}
        >
          {passage
            ? 'You selected other text. Your comment stays on the passage above.'
            : 'You selected text. Your comment stays on the whole page.'}
        </Note>
      )}
      {expanded && !passage && (
        <FormGroup state={server.at('title') ? 'error' : 'default'}>
          <Label htmlFor={titleId}>Title (optional)</Label>
          <TextInput id={titleId} value={title} onValueChange={setTitle} />
          {server.at('title') && (
            <FormGroup.Error role="alert">{server.at('title')}</FormGroup.Error>
          )}
        </FormGroup>
      )}
      <FormGroup state={server.at('body') ? 'error' : 'default'}>
        <Label htmlFor={bodyId} className="tw:sr-only">
          {label}
        </Label>
        <Textarea
          id={bodyId}
          key={`${passage ? passage.exact : 'page'}:${state.focusTick}`}
          autoFocus={passage !== null}
          minRows={expanded ? 3 : 2}
          value={body}
          placeholder={passage ? 'Comment on this passage…' : `${whole}…`}
          onFocus={() => setOpen(true)}
          onValueChange={setBody}
          onKeyDown={(event) => {
            if (event.key !== 'Enter' || !(event.metaKey || event.ctrlKey)) return
            event.preventDefault()
            submit()
          }}
          maxLength={204800}
        />
        {expanded && (
          <FormGroup.Help>
            {showing && showing !== head
              ? `About v${showing}, an older version.`
              : `About v${head ?? '—'}, the current version.`}{' '}
            Markdown works.
          </FormGroup.Help>
        )}
        {expanded && owner !== null && (
          <FormGroup.Help>
            {owner.trim()
              ? `${owner.trim()} can see this comment.`
              : 'The owner can see this comment.'}
          </FormGroup.Help>
        )}
        {expanded && guestDiscussionNote(state.query.data?.guest_visibility) && (
          <FormGroup.Help>{guestDiscussionNote(state.query.data?.guest_visibility)}</FormGroup.Help>
        )}
        {server.at('body') && <FormGroup.Error role="alert">{server.at('body')}</FormGroup.Error>}
        {withImages && images.problem && (
          <FormGroup.Error role="alert">{images.problem}</FormGroup.Error>
        )}
      </FormGroup>
      {server.rest && <Note tone="danger">{server.rest}</Note>}
      <div className="tw:flex tw:justify-end tw:gap-2">
        {withImages && (
          <AddImageButton
            size="small"
            disabledReason={post.isPending ? 'Posting the comment.' : undefined}
            onFiles={images.add}
          />
        )}
        {expanded && (
          <Button
            variant="invisible"
            size="small"
            disabled={post.isPending}
            onClick={() => {
              setOpen(false)
              setTitle('')
              setBody('')
              state.setPassage(null)
              state.setOffer(null)
              post.reset()
            }}
          >
            Cancel
          </Button>
        )}
        <Button
          size="small"
          disabled={post.isPending}
          disabledReason={
            images.uploading ? UPLOAD_WAIT : body.trim() ? undefined : 'Write a comment first.'
          }
          onClick={submit}
        >
          {post.isPending ? 'Posting…' : 'Post'}
        </Button>
      </div>
    </div>
  )
}

function useToastClearance() {
  const [el, setEl] = useState<HTMLDivElement | null>(null)
  useEffect(() => {
    if (!el || typeof ResizeObserver === 'undefined') return
    const html = document.documentElement
    const place = () => {
      const top = el.getBoundingClientRect().top
      if (top <= 0) return
      html.style.setProperty(
        '--comment-composer-clearance',
        `${Math.round(window.innerHeight - top)}px`,
      )
      html.dataset.commentComposer = ''
    }
    place()
    const observer = new ResizeObserver(place)
    observer.observe(el)
    window.addEventListener('resize', place)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', place)
      delete html.dataset.commentComposer
      html.style.removeProperty('--comment-composer-clearance')
    }
  }, [el])
  return setEl
}
