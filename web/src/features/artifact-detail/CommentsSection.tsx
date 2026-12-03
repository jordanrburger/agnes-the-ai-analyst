import { Button, FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouteContext } from '@tanstack/react-router'
import { useId, useState } from 'react'
import {
  ConfirmAction,
  FilterTabs,
  LongList,
  Note,
  QUICK_FILTER_THRESHOLD,
  matchesAllTerms,
} from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { toast } from '../../patterns/toast'
import { KEYS, type ArtifactDetailApi, type CommentFilter, type CommentStatus } from './api'
import { CommentCard } from './CommentCard'
import { useCommentReactions } from './commentReactions'
import { AddImageButton, useCommentImages } from './CommentImageDrop'
import {
  COMMENT_BODY_MAX,
  COMMENT_TITLE_MAX,
  commentHeading,
  emptyText,
  guestDiscussionNote,
} from './comments'
import { humanError, placeErrors } from '../../api/errorMessages'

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
  commentsVisible: boolean
  reviewUrl: string | null | undefined
  liveVersions: number[]
  importedFirst?: boolean
  imagesEnabled?: boolean
  onChanged: () => void
}

export function CommentsSection({
  client,
  artifactId,
  canModerate,
  trashed,
  head,
  foldUrl,
  commentsVisible,
  reviewUrl,
  liveVersions,
  importedFirst = false,
  imagesEnabled = false,
  onChanged,
}: CommentsSectionProps) {
  const ids = { title: useId(), body: useId() }
  const csrfToken = useRouteContext({ from: '__root__' }).bootstrap.csrf_token
  const queryClient = useQueryClient()
  const [filter, setFilter] = useState<CommentFilter>('open')
  const [confirm, setConfirm] = useState<Pending>(null)
  const [title, setTitle] = useState('')
  const [body, setBody] = useState('')
  const [problem, setProblem] = useState<string | null>(null)
  const list = useQuery({
    queryKey: KEYS.comments(artifactId, filter),
    queryFn: () => client.comments(artifactId, filter),
  })
  const reactionsOf = useCommentReactions({
    queryKey: ['artifact-detail', artifactId, 'comments'],
    send: (change) =>
      client.reactToComment(artifactId, change.threadId, {
        comment_id: change.commentId,
        reaction: change.reaction,
      }),
    mayReact: list.data?.may_comment === true,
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
    onError: (error) => setProblem(`Could not update the comment: ${humanError(error)}`),
  })
  const post = useMutation({
    mutationFn: () =>
      client.postComment(artifactId, {
        body: body.trim(),
        ...(title.trim() ? { title: title.trim() } : {}),
        ...(head ? { version: head } : {}),
      }),
    meta: { errorShownInline: true },
    onSuccess: () => {
      toast.success('Comment posted')
      setTitle('')
      setBody('')
      setFilter('open')
      refresh()
    },
  })
  const posted = placeErrors(post.error, { title: [], body: ['too_large'] })
  const images = useCommentImages({
    artifactId,
    csrfToken,
    fieldId: ids.body,
    setBody,
    busy: post.isPending ? 'Wait until the comment is posted, then add the image.' : null,
  })

  const data = list.data
  const scope = data?.scope ?? 'all'
  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
      {canModerate ? (
        <p className="tw:m-0 tw:text-muted-foreground">
          Readers comment on passages on the review page, or send a document comment (often from
          their assistant). Fold them into a new version, then mark each addressed in that version.
          {foldUrl && (
            <>
              {' '}
              <em>Incorporate into a new version</em> opens a chat about this artifact with that
              request ready to send — the version and the status change are yours to approve there.
            </>
          )}
          {!commentsVisible &&
            ' Comments are private to their authors: only Editors see every comment.'}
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
      <FilterTabs
        label="Show comments"
        tabs={FILTERS.map((f) => ({
          ...f,
          ...(data
            ? {
                count:
                  f.value === 'all'
                    ? data.counts.open + data.counts.addressed + data.counts.dismissed
                    : data.counts[f.value],
              }
            : {}),
        }))}
        value={filter}
        onChange={(value) => isFilter(value) && setFilter(value)}
      />
      {list.isError ? (
        <Note tone="danger">Could not load comments: {humanError(list.error)}</Note>
      ) : !data ? (
        <StateView state="loading" message="Loading comments" />
      ) : data.data.length === 0 ? (
        <p className="tw:m-0 tw:text-muted-foreground">{emptyText(filter, scope)}</p>
      ) : (
        <LongList
          rows={data.data}
          noun={{ one: 'comment', other: 'comments' }}
          initialCount={10}
          searchFrom={QUICK_FILTER_THRESHOLD}
          matches={(row, query) =>
            matchesAllTerms(
              [commentHeading(row), String(row.body ?? ''), row.author_name ?? ''],
              query,
            )
          }
        >
          {(visible, state) =>
            state === 'nothing_found' ? (
              <p className="tw:m-0 tw:text-muted-foreground">No comment matches.</p>
            ) : (
              <ul className="tw:m-0 tw:list-none tw:p-0">
                {visible.map((row) => (
                  <CommentCard
                    key={row.id}
                    row={row}
                    canModerate={data.may_moderate}
                    reactions={reactionsOf(row, row.id)}
                    foldUrl={foldUrl}
                    reviewUrl={reviewUrl}
                    liveVersions={liveVersions}
                    importedFirst={importedFirst}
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
            )
          }
        </LongList>
      )}
      {problem && (
        <Note tone="danger" role="alert">
          {problem}
        </Note>
      )}
      {posted.rest && (
        <Note tone="danger" role="alert">
          Could not post the comment: {posted.rest}
        </Note>
      )}
      {data?.may_comment && (
        <div className="tw:flex tw:flex-col tw:gap-2" {...(imagesEnabled ? images.form : {})}>
          <p className="tw:m-0 tw:font-semibold">Write a document comment</p>
          <FormGroup state={posted.at('title') ? 'error' : 'default'}>
            <Label htmlFor={ids.title}>Title (optional)</Label>
            <TextInput
              id={ids.title}
              value={title}
              maxLength={COMMENT_TITLE_MAX}
              placeholder="Positioning — round 1"
              onValueChange={setTitle}
            />
            {posted.at('title') && (
              <FormGroup.Error role="alert">{posted.at('title')}</FormGroup.Error>
            )}
          </FormGroup>
          <FormGroup state={posted.at('body') ? 'error' : 'default'}>
            <Label htmlFor={ids.body}>Comment (Markdown)</Label>
            <Textarea
              id={ids.body}
              value={body}
              maxLength={COMMENT_BODY_MAX}
              minRows={4}
              onValueChange={setBody}
            />
            {head && <FormGroup.Help>About v{head} (the current version).</FormGroup.Help>}
            {guestDiscussionNote(data?.guest_visibility) && (
              <FormGroup.Help>{guestDiscussionNote(data?.guest_visibility)}</FormGroup.Help>
            )}
            {posted.at('body') && (
              <FormGroup.Error role="alert">{posted.at('body')}</FormGroup.Error>
            )}
            {images.problem && <FormGroup.Error role="alert">{images.problem}</FormGroup.Error>}
          </FormGroup>
          <div className="tw:flex tw:items-center tw:gap-2">
            {imagesEnabled && (
              <AddImageButton
                disabledReason={post.isPending ? 'Posting the comment.' : undefined}
                onFiles={images.add}
              />
            )}
            <Button
              disabled={post.isPending || images.uploading}
              disabledReason={
                images.uploading ? 'Wait for the image to finish uploading.' : undefined
              }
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
