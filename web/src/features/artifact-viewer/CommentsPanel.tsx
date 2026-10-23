import { Button, FormGroup, Label, Select, TextInput, Textarea } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import {
  ConfirmAction,
  DialogShell,
  ListRow,
  OverflowMenu,
  type OverflowMenuItem,
  Segmented,
  StateView,
  Timestamp,
} from '../../patterns'
import { ProseInline } from '../../patterns/ProseView'
import { toast } from '../../patterns/toast'
import { VIEWER_KEYS } from './api'

type Thread = components['schemas']['ArtifactCommentThread']
type Comments = components['schemas']['ArtifactCommentsResponse']
type Filter = 'open' | 'addressed' | 'dismissed' | 'all'

const FILTERS: { value: Filter; label: string }[] = [
  { value: 'open', label: 'Open' },
  { value: 'addressed', label: 'Addressed' },
  { value: 'dismissed', label: 'Dismissed' },
  { value: 'all', label: 'All' },
]

export function commentsApi(api: ApiClient, id: string) {
  const path = { artifact_id: id }
  return {
    list: async (status: Filter) => {
      const { data, error, response } = await api.GET('/api/artifacts/{artifact_id}/comments', {
        params: { path, query: status === 'all' ? {} : { status } },
      } as never)
      if (error || !response.ok) throw new Error('Comments couldn’t be loaded.')
      return data as unknown as Comments
    },
    setStatus: async (threadId: string, body: Record<string, unknown>) => {
      const { error, response } = await api.PATCH(
        '/api/artifacts/{artifact_id}/comments/{thread_id}',
        { params: { path: { ...path, thread_id: threadId } }, body } as never,
      )
      if (error || !response.ok)
        throw new Error(detailText(error) ?? 'The comment couldn’t be updated.')
    },
    post: async (body: { body: string; title?: string }) => {
      const { error, response } = await api.POST('/api/artifacts/{artifact_id}/comments', {
        params: { path },
        body,
      } as never)
      if (error || !response.ok)
        throw new Error(detailText(error) ?? 'The comment couldn’t be posted.')
    },
  }
}

function detailText(error: unknown): string | null {
  const detail = (error as { detail?: unknown } | undefined)?.detail
  if (typeof detail === 'string') return detail
  if (detail && typeof detail === 'object' && 'message' in detail)
    return String((detail as { message: unknown }).message)
  return null
}

function heading(t: Thread): string {
  if (t.kind === 'document') {
    const first =
      (t.body ?? '')
        .trim()
        .split('\n')[0]
        ?.replace(/^#+\s*/, '') ?? ''
    return t.title || first.slice(0, 120) || 'Document comment'
  }
  const exact = String((t.selector as { exact?: string } | null)?.exact ?? '')
  return `“${exact.slice(0, 120)}”`
}

export interface CommentsContext {
  api: ApiClient
  id: string
  manage: boolean
  versions: number[]
  head: number | null
  reviewUrl: string | null
  foldUrl: string | null
  onShowVersion: (n: number) => void
}

type Pending = { thread: Thread; kind: 'dismiss' | 'withdraw' | 'address' } | null

export function useComments(ctx: CommentsContext) {
  const [filter, setFilter] = useState<Filter>('open')
  const client = commentsApi(ctx.api, ctx.id)
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: [...VIEWER_KEYS.threads(ctx.id), 'panel', filter],
    queryFn: () => client.list(filter),
  })
  const counts = query.data?.counts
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
    onError: (e) =>
      toast.error(e instanceof Error ? e.message : 'The comment couldn’t be updated.'),
  })
  const [pending, setPending] = useState<Pending>(null)
  return { filter, setFilter, query, counts, status, pending, setPending, refresh, client }
}

export type CommentsState = ReturnType<typeof useComments>

export function CommentsBody({ ctx, state }: { ctx: CommentsContext; state: CommentsState }) {
  const { query, counts, filter, setFilter } = state
  const data = query.data
  const scopeOwn = data?.scope === 'own'
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        {scopeOwn
          ? 'Only Editors see every comment here; you see your own.'
          : ctx.manage
            ? 'Fold open comments into a new version, then mark each addressed in that version.'
            : 'Comments from everyone who works on this artifact.'}
      </p>
      <Segmented
        type="single"
        size="small"
        aria-label="Which comments"
        value={filter}
        onValueChange={(v: string) => v && setFilter(v as Filter)}
      >
        {FILTERS.map((f) => (
          <Segmented.Item key={f.value} value={f.value}>
            {f.label}
            {counts && f.value !== 'all' ? ` ${counts[f.value]}` : ''}
          </Segmented.Item>
        ))}
      </Segmented>
      {query.isPending ? (
        <StateView state="loading" message="Loading comments…" />
      ) : query.isError ? (
        <StateView state="failed" message="Comments couldn’t be loaded." />
      ) : data && data.data.length === 0 ? (
        <StateView
          state="empty"
          message={`${filter === 'open' ? 'No open comments.' : 'No comments here.'}${scopeOwn ? ' You see only your own comments.' : ''}`}
        />
      ) : (
        <div className="tw:flex tw:flex-col tw:gap-1">
          {data?.data.map((t) => (
            <CommentRow key={t.id} t={t} ctx={ctx} state={state} />
          ))}
        </div>
      )}
      {state.pending?.kind === 'address' && (
        <AddressDialog ctx={ctx} state={state} thread={state.pending.thread} />
      )}
      {state.pending && state.pending.kind !== 'address' && (
        <ConfirmAction
          open
          title={
            state.pending.kind === 'dismiss' ? 'Dismiss this comment?' : 'Withdraw your comment?'
          }
          body={
            state.pending.kind === 'dismiss'
              ? 'It stays in the list as dismissed; its author can see that.'
              : 'It stays in the list as withdrawn.'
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

function preview(t: Thread, body: string): string | undefined {
  const lines = body.split('\n').filter((l) => l.trim())
  const rest = t.kind === 'document' && !t.title ? lines.slice(1) : lines
  return rest[0]?.trim() || undefined
}

function statusText(t: Thread): string | null {
  if (t.status === 'addressed') return `Addressed in v${t.addressed_in_version ?? '?'}`
  if (t.status === 'dismissed') return 'Dismissed'
  return null
}

function CommentRow({ t, ctx, state }: { t: Thread; ctx: CommentsContext; state: CommentsState }) {
  const [open, setOpen] = useState(false)
  const replies = t.replies?.length ?? 0
  const passage = t.kind !== 'document'
  const lead = ctx.head ?? ctx.versions[0] ?? null
  const body = (t.body ?? '').trim()
  const items: OverflowMenuItem[] = []
  if (passage && t.version_number)
    items.push({
      label: `Show v${t.version_number}`,
      onSelect: () => ctx.onShowVersion(t.version_number!),
    })
  if (passage && ctx.reviewUrl)
    items.push({
      label: 'Open on the page',
      href: `${ctx.reviewUrl}${t.version_number ? `?v=${t.version_number}` : ''}`,
      external: true,
    })
  if (ctx.manage && t.status === 'open') {
    if (ctx.foldUrl)
      items.push({
        label: 'Incorporate into a new version',
        href: `${ctx.foldUrl}&comment=${encodeURIComponent(t.id)}`,
        separator: items.length > 0,
      })
    if (lead !== null)
      items.push({
        label: `Mark addressed in v${lead}`,
        separator: !ctx.foldUrl && items.length > 0,
        onSelect: () =>
          state.status.mutate({
            thread: t,
            body: { status: 'addressed', addressed_in_version: lead },
            done: `Marked addressed in v${lead}`,
          }),
      })
    if (ctx.versions.length > 1)
      items.push({
        label: 'Mark addressed in another version…',
        onSelect: () => state.setPending({ thread: t, kind: 'address' }),
      })
    items.push({
      label: 'Dismiss',
      onSelect: () => state.setPending({ thread: t, kind: 'dismiss' }),
    })
  }
  if (ctx.manage && t.status !== 'open')
    items.push({
      label: 'Reopen',
      separator: items.length > 0,
      onSelect: () =>
        state.status.mutate({ thread: t, body: { status: 'open' }, done: 'Comment reopened' }),
    })
  if (!ctx.manage && t.mine && t.status === 'open')
    items.push({
      label: 'Withdraw',
      separator: items.length > 0,
      onSelect: () => state.setPending({ thread: t, kind: 'withdraw' }),
    })
  const status = statusText(t)
  return (
    <div className="tw:flex tw:flex-col">
      <ListRow
        size="large"
        title={heading(t)}
        sub={[
          t.author_name || 'A reader',
          t.version_number ? `on v${t.version_number}` : null,
          passage ? null : 'whole document',
          replies > 0 ? `${replies} ${replies === 1 ? 'reply' : 'replies'}` : null,
          status,
        ]
          .filter(Boolean)
          .join(' · ')}
        note={open ? undefined : preview(t, body)}
        meta={<Timestamp value={t.created_at ? String(t.created_at) : null} />}
        muted={t.status !== 'open'}
        expanded={open}
        onClick={() => setOpen((v) => !v)}
        action={
          items.length > 0 ? (
            <OverflowMenu label={`Actions for this comment`} items={items} variant="invisible" />
          ) : undefined
        }
      />
      {open && (
        <div className="tw:flex tw:flex-col tw:gap-2 tw:pb-3 tw:pl-1">
          <ProseInline source={body} />
          {t.status_note && (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">Note: {t.status_note}</p>
          )}
        </div>
      )}
    </div>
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
      title="Mark addressed in which version?"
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
                done: `Marked addressed in v${version}`,
              })
            }
          >
            Mark addressed
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor={id}>Version that addressed it</Label>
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
  trashed,
}: {
  state: CommentsState
  head: number | null
  trashed: boolean
}) {
  const titleId = useId()
  const bodyId = useId()
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const post = useMutation({
    mutationFn: () => state.client.post({ body, ...(title.trim() ? { title: title.trim() } : {}) }),
    meta: { errorShownInline: true },
    onSuccess: () => {
      setTitle('')
      setBody('')
      toast.success('Comment posted')
      state.setFilter('open')
      void state.refresh()
    },
  })
  if (trashed)
    return (
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        It’s in the trash and takes no new comments.
      </p>
    )
  if (state.query.data && !state.query.data.may_comment)
    return (
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Your access lets you read comments but not write them.
      </p>
    )
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <FormGroup>
        <Label htmlFor={titleId}>Title (optional)</Label>
        <TextInput id={titleId} value={title} onValueChange={setTitle} />
      </FormGroup>
      <FormGroup>
        <Label htmlFor={bodyId}>Comment on the whole document</Label>
        <Textarea id={bodyId} minRows={3} value={body} onValueChange={setBody} maxLength={204800} />
      </FormGroup>
      {post.error && (
        <p className="tw:m-0 tw:text-sm tw:text-destructive" role="alert">
          {post.error instanceof Error ? post.error.message : 'The comment couldn’t be posted.'}
        </p>
      )}
      <div className="tw:flex tw:items-center tw:gap-2">
        <span className="tw:text-sm tw:text-muted-foreground">
          About v{head ?? '—'} (the current version). Markdown works.
        </span>
        <Button
          className="tw:ml-auto"
          disabled={post.isPending || !body.trim()}
          onClick={() => post.mutate()}
        >
          {post.isPending ? 'Posting…' : 'Post'}
        </Button>
      </div>
    </div>
  )
}
