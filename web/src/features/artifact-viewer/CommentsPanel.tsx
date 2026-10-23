import { Badge, Button, FormGroup, Label, Select, TextInput, Textarea } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import {
  AppLink,
  ConfirmAction,
  ReadMore,
  Segmented,
  StateView,
  StatusMark,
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

function Status({ t }: { t: Thread }) {
  if (t.status === 'addressed')
    return <StatusMark tone="ready" label={`Addressed in v${t.addressed_in_version ?? '?'}`} />
  if (t.status === 'dismissed') return <StatusMark tone="stopped" label="Dismissed" />
  return <StatusMark tone="found" label="Open" />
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

type Pending = { thread: Thread; kind: 'dismiss' | 'withdraw' } | null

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
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-3 tw:p-0">
          {data?.data.map((t) => (
            <li key={t.id}>
              <CommentCard t={t} ctx={ctx} state={state} />
            </li>
          ))}
        </ul>
      )}
      {state.pending && (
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

function CommentCard({ t, ctx, state }: { t: Thread; ctx: CommentsContext; state: CommentsState }) {
  const versionId = useId()
  const [addressIn, setAddressIn] = useState(String(ctx.head ?? ctx.versions[0] ?? ''))
  const replies = t.replies?.length ?? 0
  const busy = state.status.isPending
  const passage = t.kind !== 'document'
  return (
    <div className="tw:flex tw:flex-col tw:gap-2 tw:rounded-lg tw:border tw:border-border tw:p-3">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-sm tw:text-muted-foreground">
        <span className="tw:font-medium tw:text-foreground">{t.author_name || 'A reader'}</span>
        {t.version_number ? <span>on v{t.version_number}</span> : null}
        <Timestamp value={t.created_at ? String(t.created_at) : null} />
        {replies > 0 && <span>{`${replies} ${replies === 1 ? 'reply' : 'replies'}`}</span>}
        <span className="tw:ml-auto">
          <Status t={t} />
        </span>
      </div>
      <div className="tw:flex tw:items-center tw:gap-2">
        <span className="tw:font-medium">{heading(t)}</span>
        <Badge variant="pill" color="gray-inverse">
          {passage ? 'passage' : 'document'}
        </Badge>
      </div>
      <ReadMore lines={3}>
        <ProseInline source={t.body ?? ''} />
      </ReadMore>
      {t.status_note && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">Note: {t.status_note}</p>
      )}
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        {passage && t.version_number ? (
          <Button
            variant="secondary"
            size="small"
            onClick={() => t.version_number && ctx.onShowVersion(t.version_number)}
          >
            Show v{t.version_number}
          </Button>
        ) : null}
        {passage && ctx.reviewUrl ? (
          <Button variant="secondary" size="small" asChild>
            <AppLink
              href={`${ctx.reviewUrl}${t.version_number ? `?v=${t.version_number}` : ''}`}
              target="_blank"
              rel="noopener noreferrer"
            >
              Open on the page ↗
            </AppLink>
          </Button>
        ) : null}
        {ctx.manage && t.status === 'open' && (
          <>
            {ctx.foldUrl && (
              <Button variant="secondary" size="small" asChild>
                <AppLink href={`${ctx.foldUrl}&comment=${encodeURIComponent(t.id)}`}>
                  Incorporate into a new version
                </AppLink>
              </Button>
            )}
            {ctx.versions.length > 0 && (
              <span className="tw:flex tw:items-center tw:gap-1">
                <Button
                  variant="secondary"
                  size="small"
                  disabled={busy}
                  onClick={() =>
                    state.status.mutate({
                      thread: t,
                      body: { status: 'addressed', addressed_in_version: Number(addressIn) },
                      done: `Marked addressed in v${addressIn}`,
                    })
                  }
                >
                  Mark addressed in
                </Button>
                <Label htmlFor={versionId} className="tw:sr-only">
                  Version that addressed it
                </Label>
                <Select
                  id={versionId}
                  items={ctx.versions.map((n) => ({ value: String(n), label: `v${n}` }))}
                  value={addressIn}
                  onValueChange={setAddressIn}
                />
              </span>
            )}
            <Button
              variant="secondary"
              size="small"
              disabled={busy}
              onClick={() => state.setPending({ thread: t, kind: 'dismiss' })}
            >
              Dismiss
            </Button>
          </>
        )}
        {ctx.manage && t.status !== 'open' && (
          <Button
            variant="secondary"
            size="small"
            disabled={busy}
            onClick={() =>
              state.status.mutate({ thread: t, body: { status: 'open' }, done: 'Comment reopened' })
            }
          >
            Reopen
          </Button>
        )}
        {!ctx.manage && t.mine && t.status === 'open' && (
          <Button
            variant="secondary"
            size="small"
            disabled={busy}
            onClick={() => state.setPending({ thread: t, kind: 'withdraw' })}
          >
            Withdraw
          </Button>
        )}
      </div>
    </div>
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
