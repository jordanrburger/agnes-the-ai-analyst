import { Button, FormGroup, Label, Select, Textarea, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { ConfirmAction, Note } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetailApi, type CommentFilter, type CommentStatus } from './api'
import { CommentCard } from './CommentCard'
import { COMMENT_BODY_MAX, COMMENT_TITLE_MAX, countsText, emptyText } from './comments'

const FILTERS: { value: CommentFilter; label: string }[] = [
  { value: 'open', label: 'Open' },
  { value: 'addressed', label: 'Addressed' },
  { value: 'dismissed', label: 'Dismissed' },
  { value: 'all', label: 'All' },
]

const isFilter = (value: string): value is CommentFilter => FILTERS.some((f) => f.value === value)

type Pending = { kind: 'dismiss' | 'withdraw'; threadId: string } | null

export interface CommentsSectionProps {
  client: ArtifactDetailApi
  artifactId: string
  canModerate: boolean
  trashed: boolean
  head: number | null | undefined
  foldUrl: string | null | undefined
  reviewUrl: string | null | undefined
  liveVersions: number[]
  onChanged: () => void
}

export function CommentsSection({
  client,
  artifactId,
  canModerate,
  trashed,
  head,
  foldUrl,
  reviewUrl,
  liveVersions,
  onChanged,
}: CommentsSectionProps) {
  const ids = { filter: useId(), title: useId(), body: useId() }
  const queryClient = useQueryClient()
  const [filter, setFilter] = useState<CommentFilter>('open')
  const [confirm, setConfirm] = useState<Pending>(null)
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const [problem, setProblem] = useState<string | null>(null)
  const [all, setAll] = useState(false)
  const list = useQuery({
    queryKey: KEYS.comments(artifactId, filter),
    queryFn: () => client.comments(artifactId, filter),
  })
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ['artifact-detail', artifactId, 'comments'] })
    onChanged()
  }
  const status = useMutation({
    mutationFn: (change: {
      threadId: string
      status: CommentStatus
      version?: number
      done: string
    }) =>
      client.setCommentStatus(artifactId, change.threadId, {
        status: change.status,
        ...(change.version ? { addressed_in_version: change.version } : {}),
      }),
    onSuccess: (_row, change) => {
      toast.success(change.done)
      setConfirm(null)
      refresh()
    },
    onError: (error) => setProblem(`Could not update the comment: ${error.message}`),
  })
  const post = useMutation({
    mutationFn: () =>
      client.postComment(artifactId, {
        body: body.trim(),
        ...(title.trim() ? { title: title.trim() } : {}),
        ...(head ? { version: head } : {}),
      }),
    onSuccess: () => {
      toast.success('Comment posted')
      setTitle('')
      setBody('')
      setFilter('open')
      refresh()
    },
    onError: (error) => setProblem(`Could not post the comment: ${error.message}`),
  })

  const data = list.data
  const scope = data?.scope ?? 'all'
  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
      {canModerate ? (
        <p className="tw:m-0 tw:text-muted-foreground">
          Readers comment on passages on the review page, or send a document comment (often from
          their assistant). Fold them into a new version, then mark each addressed in that version.
          {foldUrl &&
            ' “Incorporate into a new version” opens a chat about this artifact with that request ready to send — the version and the status change are yours.'}
        </p>
      ) : (
        <p className="tw:m-0 tw:text-muted-foreground">
          {scope === 'own'
            ? 'Only Editors see every comment here; you see your own.'
            : 'Comments from everyone who works on this artifact.'}{' '}
          {data?.may_comment
            ? 'Comment on a passage on the review page, or write a document comment below — your notes or a complete suggested text, in Markdown.'
            : trashed
              ? 'This artifact is in the trash, so it takes no new comments.'
              : 'Only Commenters and Editors may comment on this artifact.'}
        </p>
      )}
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-3">
        <Label id={ids.filter}>Show</Label>
        <Select
          aria-labelledby={ids.filter}
          items={FILTERS}
          value={filter}
          onValueChange={(value) => value && isFilter(value) && setFilter(value)}
        />
        {data && <span className="tw:text-muted-foreground">{countsText(data.counts)}</span>}
      </div>
      {list.isError ? (
        <Note tone="danger">Could not load comments: {list.error.message}</Note>
      ) : !data ? (
        <StateView state="loading" message="Loading comments" />
      ) : data.data.length === 0 ? (
        <p className="tw:m-0 tw:text-muted-foreground">{emptyText(filter, scope)}</p>
      ) : (
        <ul className="tw:m-0 tw:list-none tw:p-0">
          {(all ? data.data : data.data.slice(0, 10)).map((row) => (
            <CommentCard
              key={row.id}
              row={row}
              canModerate={data.may_moderate}
              foldUrl={foldUrl}
              reviewUrl={reviewUrl}
              liveVersions={liveVersions}
              busy={status.isPending}
              onAddressed={(version) =>
                status.mutate({
                  threadId: row.id,
                  status: 'addressed',
                  version,
                  done: `Marked addressed in v${version}`,
                })
              }
              onDismiss={() => setConfirm({ kind: 'dismiss', threadId: row.id })}
              onReopen={() =>
                status.mutate({ threadId: row.id, status: 'open', done: 'Comment reopened' })
              }
              onWithdraw={() => setConfirm({ kind: 'withdraw', threadId: row.id })}
            />
          ))}
        </ul>
      )}
      {data && !all && data.data.length > 10 && (
        <div>
          <Button variant="invisible" size="small" onClick={() => setAll(true)}>
            Show all ({data.data.length})
          </Button>
        </div>
      )}
      {problem && (
        <Note tone="danger" role="alert">
          {problem}
        </Note>
      )}
      {data?.may_comment && (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <p className="tw:m-0 tw:font-semibold">Write a document comment</p>
          <FormGroup>
            <Label htmlFor={ids.title}>Title (optional)</Label>
            <TextInput
              id={ids.title}
              value={title}
              maxLength={COMMENT_TITLE_MAX}
              placeholder="Positioning — round 1"
              onValueChange={setTitle}
            />
          </FormGroup>
          <FormGroup>
            <Label htmlFor={ids.body}>Comment (Markdown)</Label>
            <Textarea
              id={ids.body}
              value={body}
              maxLength={COMMENT_BODY_MAX}
              minRows={4}
              onValueChange={setBody}
            />
            {head && <FormGroup.Help>About v{head} (the current version).</FormGroup.Help>}
          </FormGroup>
          <div>
            <Button
              disabled={post.isPending}
              onClick={() => (body.trim() ? post.mutate() : setProblem('Write the comment first.'))}
            >
              {post.isPending ? 'Posting…' : 'Post'}
            </Button>
          </div>
        </div>
      )}
      {confirm && (
        <ConfirmAction
          open
          title={confirm.kind === 'dismiss' ? 'Dismiss this comment?' : 'Withdraw your comment?'}
          body={
            confirm.kind === 'dismiss'
              ? 'It stays in the list as dismissed; its author can see that.'
              : 'It stays in the list as withdrawn.'
          }
          confirmLabel={confirm.kind === 'dismiss' ? 'Dismiss' : 'Withdraw'}
          tone="danger"
          busy={status.isPending}
          onCancel={() => setConfirm(null)}
          onConfirm={() =>
            status.mutate({
              threadId: confirm.threadId,
              status: 'dismissed',
              done: confirm.kind === 'dismiss' ? 'Comment dismissed' : 'Comment withdrawn',
            })
          }
        />
      )}
    </div>
  )
}
