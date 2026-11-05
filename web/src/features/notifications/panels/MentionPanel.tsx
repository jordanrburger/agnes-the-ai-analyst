import { AppLink } from '../../../patterns/AppLink'
import { Button, Skeleton, Textarea } from '@keboola/design'
import { Markdown } from '../../../patterns/markdown'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useMemo, useState } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError } from '../../../api/errors'
import { StateView, Timestamp } from '../../../patterns'
import { LeaveGuard } from '../../../patterns/leaveGuard'
import type { NotificationItem } from '../api'
import { artifactPanelApi, type CommentReply, type CommentThread } from './api'
import { bodyParts } from './panelFor'
import { Unavailable } from './Unavailable'

export interface MentionPanelProps {
  api: ApiClient
  item: NotificationItem
  artifactId: string
  threadId: string | null
  replyId?: string | null
  openUrl: string | null
  now: Date
  onMarkRead: (item: NotificationItem) => void
}

const WRAP_STYLE = { padding: '20px 24px' } as const
const MESSAGE_STYLE = {
  border: '1px solid var(--ds-border)',
  borderRadius: 8,
  padding: '12px 14px',
  background: 'var(--ds-surface)',
} as const

export function replyErrorMessage(error: unknown): string {
  if (error instanceof ApiError && error.status === 403) {
    return "You can't reply to this thread."
  }
  if (error instanceof ApiError && error.status === 404) {
    return "This thread isn't available any more."
  }
  return "Your reply couldn't be sent. Try again."
}

function Message({ message, now }: { message: CommentThread | CommentReply; now: Date }) {
  const at = message.created_at
  return (
    <article style={MESSAGE_STYLE}>
      <header className="tw:flex tw:items-baseline tw:gap-2 tw:text-sm">
        <strong className="tw:text-foreground">{message.author_name ?? 'Someone'}</strong>
        {at && (
          <span className="tw:text-muted-foreground">
            <Timestamp value={at} now={now} />
          </span>
        )}
      </header>
      <div className="tw:mt-2 tw:text-sm">
        <Markdown>{message.body ?? ''}</Markdown>
      </div>
    </article>
  )
}

function ReplyBox({
  onSend,
  pending,
  error,
}: {
  onSend: (body: string) => Promise<unknown>
  pending: boolean
  error: string | null
}) {
  const [draft, setDraft] = useState('')
  const id = useId()
  const body = draft.trim()
  return (
    <form
      className="tw:flex tw:flex-col tw:gap-2"
      onSubmit={(event) => {
        event.preventDefault()
        if (!body || pending) return
        void onSend(body)
          .then(() => setDraft((current) => (current.trim() === body ? '' : current)))
          .catch(() => undefined)
      }}
    >
      <LeaveGuard dirty={body !== ''} />
      <label htmlFor={id} className="tw:sr-only">
        Reply
      </label>
      <Textarea
        id={id}
        value={draft}
        onValueChange={setDraft}
        minRows={2}
        maxRows={8}
        placeholder="Write a reply"
        disabled={pending}
      />
      {error && (
        <p role="alert" className="tw:text-sm" style={{ color: 'var(--ds-danger)' }}>
          {error}
        </p>
      )}
      <div>
        <Button
          type="submit"
          variant="primary"
          size="small"
          disabled={pending}
          disabledReason={body ? undefined : 'Write a reply first.'}
        >
          {pending ? 'Sending' : 'Reply'}
        </Button>
      </div>
    </form>
  )
}

export function MentionPanel({
  api,
  item,
  artifactId,
  threadId,
  replyId = null,
  openUrl,
  now,
  onMarkRead,
}: MentionPanelProps) {
  const client = useMemo(() => artifactPanelApi(api), [api])
  const queryClient = useQueryClient()
  const key = useMemo(
    () => ['inbox-mention-thread', artifactId, threadId ?? replyId],
    [artifactId, threadId, replyId],
  )
  const thread = useQuery({
    queryKey: key,
    queryFn: async () => {
      if (threadId) return client.thread(artifactId, threadId)
      const found = (await client.threads(artifactId)).find((entry) =>
        (entry.replies ?? []).some((r) => r.id === replyId),
      )
      if (!found) throw new ApiError('Thread not found', 404)
      return found
    },
    retry: false,
  })
  const reply = useMutation({
    meta: { errorShownInline: true },
    mutationFn: (body: string) => client.reply(artifactId, threadId ?? thread.data?.id ?? '', body),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: key }),
  })
  const sender = bodyParts(item.body).details[0]

  if (thread.isPending) {
    return (
      <div role="status" aria-busy="true" aria-label="Loading" style={WRAP_STYLE}>
        <Skeleton height="lg" />
      </div>
    )
  }
  if (thread.isError) {
    const status = thread.error instanceof ApiError ? thread.error.status : 0
    if (status === 403 || status === 404) return <Unavailable />
    return (
      <StateView
        state="failed"
        message="The comment couldn't be loaded."
        action={
          <Button size="small" variant="secondary" onClick={() => void thread.refetch()}>
            Try again
          </Button>
        }
      />
    )
  }
  const data = thread.data
  return (
    <div className="tw:flex tw:flex-col tw:gap-4" style={WRAP_STYLE}>
      <div className="tw:flex tw:flex-col tw:gap-1">
        <h2
          className="tw:m-0 tw:text-foreground"
          style={{ fontSize: 20, lineHeight: '28px', fontWeight: 600 }}
        >
          {item.title}
        </h2>
        <p className="tw:text-sm tw:text-muted-foreground">
          {sender ? `${sender} mentioned you in a comment` : 'You were mentioned in a comment'}
        </p>
      </div>
      <div className="tw:flex tw:flex-col tw:gap-2" aria-label="Comment thread" role="group">
        <Message message={data} now={now} />
        {(data.replies ?? []).map((entry) => (
          <Message key={entry.id} message={entry} now={now} />
        ))}
      </div>
      <ReplyBox
        onSend={(body) => reply.mutateAsync(body)}
        pending={reply.isPending}
        error={reply.isError ? replyErrorMessage(reply.error) : null}
      />
      {openUrl && (
        <div>
          <Button asChild variant="secondary" size="small">
            <AppLink
              href={openUrl}
              target="_blank"
              rel="noreferrer"
              onClick={() => onMarkRead(item)}
            >
              Open in document
            </AppLink>
          </Button>
        </div>
      )}
    </div>
  )
}
