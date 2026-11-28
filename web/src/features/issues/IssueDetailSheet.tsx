import { useQueryClient } from '@tanstack/react-query'
import { hostedIn } from '../../patterns/leaveGuard'
import { lazy, Suspense, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import {
  Alert,
  Badge,
  Button,
  ButtonInline,
  FileUpload,
  TooltipProvider,
} from '@keboola/design'
import {
  AppLink,
  ConfirmAction,
  ExpandableImage,
  FactList,
  LoadFailed,
  Note,
  StateView,
  StatusMark,
  Timestamp,
  dayAndClock,
  formatTimestamp,
  type Fact,
} from '../../patterns'
import { issueRef, statusBadge, type IssueViewer } from './columns'
import type { IssueComment, IssueCommentUpload, IssueDetail } from './types'
import type { CommentComposer, PendingFile } from './useCommentComposer'
import { IssueMarkdown } from './IssueMarkdown'
import { REMOVED_NOTE, useAttachmentPlaceholders } from './attachmentPlaceholders'
import {
  CHIP,
  CHIP_ERROR,
  CHIP_NAME,
  COMMENT,
  COMMENT_AUTHOR,
  COMMENT_BODY,
  COMMENT_META,
  COMMENT_SUPPORT,
  FILE_REMOVED,
  FILE_REMOVED_NOTE,
  REPORTER,
  UPLOAD_DELETE,
  UPLOAD_IMG,
  UPLOAD_LINK,
} from './styles'
import { isInlineImage, uploadUrl } from './uploads'
import { useReplyFileDrop } from './useReplyFileDrop'
import { PersonName } from './PersonName'
import { reporterEmail, reporterName, viaSuffix } from './via'
import { TEXT_LINK } from '../../patterns/textLink'

hostedIn('SidePanel')

const IssueCommentEditor = lazy(() =>
  import('./IssueCommentEditor').then((module) => ({ default: module.IssueCommentEditor })),
)

export const COMMENT_MAX_LENGTH = 8000

interface CommentFacet {
  label: string
  align: 'tw:self-start' | 'tw:self-end'
  style: CSSProperties
}

const COMMENT_FACETS = new Map<string, CommentFacet>([
  ['reporter', { label: 'Reporter', align: 'tw:self-start', style: COMMENT }],
  ['participant', { label: 'Participant', align: 'tw:self-start', style: COMMENT }],
  ['admin', { label: 'Admin', align: 'tw:self-end', style: COMMENT }],
  ['support', { label: 'Support', align: 'tw:self-end', style: COMMENT_SUPPORT }],
])

const UNKNOWN_FACET: CommentFacet = { label: 'Other', align: 'tw:self-end', style: COMMENT }

function commentFacet(kind: string): CommentFacet {
  return COMMENT_FACETS.get(kind) ?? UNKNOWN_FACET
}

export function commentBadgeLabel(comment: IssueComment): string {
  if (comment.automated) return 'Automated'
  return comment.author_team ?? commentFacet(comment.author_kind).label
}

export function issueDetailTitle(detail: IssueDetail | undefined): string {
  return detail ? issueRef(detail) + ' ' + detail.title : 'Report'
}

export function issueDetailSubtitle(detail: IssueDetail | undefined): string | undefined {
  if (!detail) return undefined
  const parts = ['Reported ' + formatTimestamp(detail.created_at)]
  if (detail.source_surface) parts.push(detail.source_surface)
  if (detail.last_activity_at)
    parts.push('last activity ' + formatTimestamp(detail.last_activity_at))
  const history = detail.external_key ? (detail.external_key_history ?? []) : []
  if (history.length > 0) parts.unshift('follows ' + [...history].reverse().join(', '))
  return parts.join(' · ')
}

function text(value: unknown): string | null {
  return typeof value === 'string' && value !== '' ? value : null
}

function isWebUrl(value: string): boolean {
  try {
    const url = new URL(value, window.location.origin)
    return url.protocol === 'http:' || url.protocol === 'https:'
  } catch {
    return false
  }
}

function contextFacts(detail: IssueDetail): Fact[] {
  const context = detail.context_json ?? {}
  const facts: Fact[] = []
  if (detail.page_url) {
    facts.push({
      label: 'Page',
      value: isWebUrl(detail.page_url) ? (
        <AppLink href={detail.page_url} external className={TEXT_LINK}>
          {detail.page_url}
        </AppLink>
      ) : (
        detail.page_url
      ),
    })
  }
  const version = [text(context.app_version), text(context.app_commit)].filter(Boolean).join(' · ')
  if (version) facts.push({ label: 'Version', value: version })
  const browser = text(context.user_agent)
  if (browser) facts.push({ label: 'Browser', value: browser })
  const viewport = text(context.viewport)
  if (viewport) facts.push({ label: 'Viewport', value: viewport })
  const session = text(context.chat_session_id)
  if (session) {
    facts.push({
      label: 'Chat session',
      value: <AppLink href={'/chat?session=' + encodeURIComponent(session)}>{session}</AppLink>,
    })
  }
  if (detail.resolved_at) {
    facts.push({
      label: 'Resolved',
      value: (
        <>
          {detail.resolved_by ? detail.resolved_by + ' · ' : ''}
          <Timestamp value={detail.resolved_at} />
        </>
      ),
    })
  }
  return facts
}

function recentErrors(detail: IssueDetail): string[] {
  const errors = detail.context_json?.recent_errors
  if (!Array.isArray(errors)) return []
  return errors.map((e) => {
    if (e && typeof e === 'object') {
      const record = e as Record<string, unknown>
      const kind = text(record.kind)
      const message = text(record.message) ?? ''
      return kind ? '[' + kind + '] ' + message : message
    }
    return String(e)
  })
}

function authorName(comment: IssueComment): string {
  const who = comment.author_display_name || comment.author_email || comment.author_id || '—'
  if (comment.automated) return 'Automated answer via ' + who
  return who + viaSuffix(comment.via)
}

function RemovedFile({ name }: { name: string }) {
  return (
    <span className="iss-file-removed tw:inline-flex tw:items-center tw:gap-2" style={FILE_REMOVED}>
      <span className="iss-file-removed-name tw:line-through">{name || 'attachment'}</span>
      <span className="iss-file-removed-note" style={FILE_REMOVED_NOTE}>
        {REMOVED_NOTE}
      </span>
    </span>
  )
}

function UploadItem({
  issueId,
  upload,
  onAskDelete,
}: {
  issueId: string
  upload: IssueCommentUpload
  onAskDelete: (upload: IssueCommentUpload) => void
}) {
  if (upload.removed) return <RemovedFile name={upload.filename} />
  const href = uploadUrl(issueId, upload.id)
  const file = isInlineImage(upload.media_type) ? (
    <ExpandableImage src={href} alt={upload.filename} style={UPLOAD_IMG} />
  ) : (
    <AppLink href={href} download={upload.filename} style={UPLOAD_LINK} className={TEXT_LINK}>
      {upload.filename}
    </AppLink>
  )
  if (!upload.deletable) return file
  return (
    <span className="iss-upload tw:inline-flex tw:items-start tw:gap-1">
      {file}
      <ButtonInline
        type="button"
        className="iss-upload-delete"
        style={UPLOAD_DELETE}
        aria-label={'Delete ' + upload.filename}
        title="Delete this file"
        onClick={() => onAskDelete(upload)}
      >
        ×
      </ButtonInline>
    </span>
  )
}

function CommentItem({
  comment,
  onAskDelete,
}: {
  comment: IssueComment
  onAskDelete: (upload: IssueCommentUpload) => void
}) {
  const uploads = comment.uploads ?? []
  const components = useAttachmentPlaceholders(comment.issue_id, {
    removed: comment.removed_attachments,
    unavailable: comment.unavailable_attachments,
    pending: comment.pending_attachments,
  })

  const facet = commentFacet(comment.author_kind)

  return (
    <li className={'tw:flex tw:flex-col tw:gap-1 ' + facet.align} style={facet.style}>
      <div className="tw:flex tw:items-center tw:gap-2" style={COMMENT_META}>
        <span style={COMMENT_AUTHOR}>{authorName(comment)}</span>
        <Badge variant="pill">{commentBadgeLabel(comment)}</Badge>
        <Timestamp value={comment.created_at} />
      </div>
      {comment.body ? (
        <div style={COMMENT_BODY}>
          <IssueMarkdown components={components}>{comment.body}</IssueMarkdown>
        </div>
      ) : null}
      {uploads.length > 0 && (
        <div className="iss-uploads tw:flex tw:flex-wrap tw:items-start tw:gap-3">
          {uploads.map((upload) => (
            <UploadItem
              key={upload.id}
              issueId={comment.issue_id}
              upload={upload}
              onAskDelete={onAskDelete}
            />
          ))}
        </div>
      )}
    </li>
  )
}

function PendingChip({
  entry,
  onRemove,
  onRetry,
}: {
  entry: PendingFile
  onRemove: (key: string) => void
  onRetry?: (key: string) => void
}) {
  return (
    <li
      className={
        'iss-chip tw:flex tw:flex-col tw:gap-1' +
        (entry.state === 'error' ? ' iss-chip--error' : '')
      }
      style={entry.state === 'error' ? CHIP_ERROR : CHIP}
    >
      {entry.previewUrl && (
        <ExpandableImage
          src={entry.previewUrl}
          alt={entry.file.name}
          className="tw:rounded"
          style={{ maxHeight: 128, maxWidth: '100%' }}
        />
      )}
      <div className="tw:flex tw:items-center tw:gap-2 tw:text-sm">
        <span style={CHIP_NAME}>{entry.file.name}</span>
        {entry.state === 'uploading' && <span>uploading…</span>}
        {entry.state === 'error' && <span>{entry.error || 'upload failed'}</span>}
        {onRetry && entry.state === 'error' && entry.commentId && (
          <Button
            type="button"
            variant="secondary"
            aria-label={'Retry ' + entry.file.name}
            onClick={() => onRetry(entry.key)}
          >
            Retry
          </Button>
        )}
        {entry.posting ? (
          <span>sending…</span>
        ) : (
          <ButtonInline
            type="button"
            className="iss-chip-drop"
            aria-label={'Remove ' + entry.file.name}
            onClick={() => onRemove(entry.key)}
          >
            ×
          </ButtonInline>
        )}
      </div>
    </li>
  )
}

function PendingChips({
  attachments,
  closed = false,
}: {
  attachments: CommentComposer['attachments']
  closed?: boolean
}) {
  if (attachments.entries.length === 0) return null
  return (
    <ul className="iss-chips tw:flex tw:flex-col tw:gap-2" id="iss-attach-chips">
      {attachments.entries.map((entry) => (
        <PendingChip
          key={entry.key}
          entry={entry}
          onRemove={attachments.onRemove}
          onRetry={closed ? undefined : attachments.onRetry}
        />
      ))}
    </ul>
  )
}

function RepliesClosed({ admin, onReportNew }: { admin: boolean; onReportNew?: () => void }) {
  return (
    <Alert>
      <div className="tw:flex tw:flex-col tw:items-start tw:gap-3">
        <p>
          {admin
            ? 'This report is closed in the support tracker, so replies are turned off.'
            : 'This report is closed. If you still need help, report a new problem.'}
        </p>
        {!admin && onReportNew && (
          <Button type="button" onClick={onReportNew}>
            Report a new problem
          </Button>
        )}
      </div>
    </Alert>
  )
}

function TrackedElsewhere({
  original,
  onOpenReport,
}: {
  original: NonNullable<IssueDetail['duplicate_of']>
  onOpenReport?: (id: string) => void
}) {
  const id = original.can_open ? original.id : null
  return (
    <Note
      tone="neutral"
      id="iss-tracked-in"
      actions={
        onOpenReport && id
          ? [{ label: 'Open #' + original.number, onClick: () => onOpenReport(id) }]
          : undefined
      }
    >
      {'This report is a duplicate of #' +
        original.number +
        ', where it is tracked.' +
        (id
          ? ' Reply there.'
          : ' You were not added to it: report a new problem if you still need help.')}
    </Note>
  )
}

function AnswerHoldNote({
  hold,
  onEscalate,
  escalating,
}: {
  hold: NonNullable<IssueDetail['answer_hold']>
  onEscalate?: () => void
  escalating?: boolean
}) {
  const staff = hold.answer_by != null
  const answering = hold.state === 'answering'
  if (!staff && !hold.can_escalate) return null
  if (staff && !answering && hold.state !== 'solved') return null
  const text = staff
    ? answering
      ? 'Held for an automated answer until ' + dayAndClock(hold.answer_by) + '.'
      : 'Waiting on the reporter after an automated answer.'
    : answering
      ? 'An automated answer is on its way.'
      : 'This report got an automated answer. A thanks closes it, and any other reply sends it to the team.'
  const ask = hold.can_escalate && onEscalate && !escalating
  return (
    <Note
      tone="neutral"
      id="iss-answer-hold"
      actions={ask ? [{ label: 'Ask for a person', onClick: onEscalate }] : undefined}
    >
      {escalating ? 'Asking for a person…' : text}
    </Note>
  )
}

export interface IssueDetailSheetBodyProps {
  detail: IssueDetail | undefined
  loading: boolean
  error: string | null
  composer: CommentComposer
  viewer?: IssueViewer
  adminPanel?: ReactNode
  participantsPanel?: ReactNode
  onReportNew?: () => void
  onOpenReport?: (id: string) => void
  onEscalate?: () => void
  escalating?: boolean
}

export function IssueDetailSheetBody({
  detail,
  loading,
  error,
  composer,
  viewer = 'reporter',
  adminPanel,
  participantsPanel,
  onReportNew,
  onOpenReport,
  onEscalate,
  escalating,
}: IssueDetailSheetBodyProps) {
  const [deleting, setDeleting] = useState<IssueCommentUpload | null>(null)
  const [deleteBusy, setDeleteBusy] = useState(false)
  const dropZone = useRef<HTMLDivElement>(null)
  const replyDrop = useReplyFileDrop(composer.attachments.onPick, dropZone)
  const queryClient = useQueryClient()
  const retry = () =>
    queryClient.refetchQueries({
      type: 'active',
      predicate: (query) => query.state.status === 'error' && query.queryKey.includes('detail'),
    })

  if (error && !detail)
    return <LoadFailed what="this report" query={{ error: new Error(error), refetch: retry }} />
  if (loading || !detail) return <StateView state="loading" message="Loading…" />

  const facts = contextFacts(detail)
  const errors = recentErrors(detail)
  const { attachments } = composer
  const reply = viewer === 'admin'
  const canSend = composer.canPost && composer.draft.length <= COMMENT_MAX_LENGTH

  const confirmDelete = async () => {
    if (!deleting) return
    setDeleteBusy(true)
    try {
      await attachments.onDeleteUpload(deleting)
    } finally {
      setDeleteBusy(false)
      setDeleting(null)
    }
  }

  return (
    <TooltipProvider>
      <div className="tw:flex tw:flex-col tw:gap-6" {...replyDrop.sheet}>
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          {detail.external_category && <Badge variant="tag">{detail.external_category}</Badge>}
          {statusBadge(detail, viewer)}
          {detail.replies_open === false && <StatusMark tone="stopped" label="Replies closed" />}
          {detail.triage && (
            <span className="tw:text-sm" id="iss-detail-team">
              {'Team: ' + (detail.triage.responder?.name ?? 'waiting for triage')}
            </span>
          )}
        </div>

        {detail.answer_hold && (
          <AnswerHoldNote
            hold={detail.answer_hold}
            onEscalate={onEscalate}
            escalating={escalating}
          />
        )}

        {detail.via?.thread_url && (
          <p id="iss-detail-thread" style={REPORTER}>
            {'Discussed in '}
            <AppLink href={detail.via.thread_url} external>
              {detail.via.name}
            </AppLink>
          </p>
        )}

        {reply && (
          <p id="iss-detail-reporter" style={REPORTER}>
            {'Reported by '}
            <PersonName name={reporterName(detail)} email={reporterEmail(detail)} />
          </p>
        )}

        {detail.body ? (
          <IssueMarkdown>{detail.body}</IssueMarkdown>
        ) : (
          <p className="tw:text-muted-foreground">No description.</p>
        )}

        {facts.length > 0 && (
          <section className="tw:flex tw:flex-col tw:gap-2">
            <h3 className="tw:text-sm tw:font-semibold">Attached automatically</h3>
            <FactList facts={facts} />
          </section>
        )}

        {errors.length > 0 && (
          <section className="tw:flex tw:flex-col tw:gap-2">
            <h3 className="tw:text-sm tw:font-semibold">Recent errors</h3>
            <ul className="tw:flex tw:flex-col tw:gap-1 tw:font-mono tw:text-xs tw:wrap-anywhere">
              {errors.map((line, index) => (
                <li key={index}>{line}</li>
              ))}
            </ul>
          </section>
        )}

        {detail.screenshot_path && (
          <section className="tw:flex tw:flex-col tw:gap-2">
            <h3 className="tw:text-sm tw:font-semibold">Screenshot</h3>
            <ExpandableImage
              src={'/api/issues/' + encodeURIComponent(detail.id) + '/screenshot'}
              alt={'Screenshot attached to ' + issueRef(detail)}
              className="tw:max-w-full tw:rounded"
            />
          </section>
        )}

        {adminPanel}

        {participantsPanel}

        <section className="tw:flex tw:flex-col tw:gap-3">
          <h3 className="tw:text-sm tw:font-semibold">
            Comments{detail.comments.length > 0 ? ' (' + detail.comments.length + ')' : ''}
          </h3>
          {detail.comments.length === 0 ? (
            <StateView state="empty" message="No comments yet." />
          ) : (
            <ul className="tw:flex tw:flex-col tw:gap-3">
              {detail.comments.map((comment) => (
                <CommentItem key={comment.id} comment={comment} onAskDelete={setDeleting} />
              ))}
            </ul>
          )}
        </section>

        {detail.replies_open === false ? (
          <div className="tw:flex tw:flex-col tw:gap-2">
            {detail.duplicate_of ? (
              <TrackedElsewhere original={detail.duplicate_of} onOpenReport={onOpenReport} />
            ) : (
              <RepliesClosed admin={reply} onReportNew={onReportNew} />
            )}
            <PendingChips attachments={attachments} closed />
          </div>
        ) : (
          <form
            className={
              'tw:flex tw:flex-col tw:gap-2' +
              (replyDrop.dragging ? ' tw:rounded-md tw:ring-2 tw:ring-primary' : '')
            }
            data-dropping={replyDrop.dragging || undefined}
            onSubmit={(event) => {
              event.preventDefault()
              if (canSend) composer.submit()
            }}
            {...replyDrop.form}
          >
            <Suspense fallback={<StateView state="loading" message="Loading the editor…" />}>
              <IssueCommentEditor
                id="issue-comment-draft"
                label={reply ? 'Reply' : 'Add a comment'}
                value={composer.draft}
                onChange={composer.setDraft}
                onSubmit={() => {
                  if (canSend) composer.submit()
                }}
                placeholder={
                  detail.external_replies_closed
                    ? 'Support closed this ticket. A reply opens a follow-up ticket.'
                    : reply
                      ? 'Reply to the reporter…'
                      : 'Add more detail, or answer a question…'
                }
                maxLength={COMMENT_MAX_LENGTH}
              />
            </Suspense>
            <PendingChips attachments={attachments} />
            <div ref={dropZone}>
              <FileUpload multiple onFilesChange={attachments.onPick}>
                <FileUpload.DropZone inputId="iss-attach-input">
                  Attach files — click to browse, drop them here, or paste a screenshot
                </FileUpload.DropZone>
              </FileUpload>
            </div>
            <div>
              <Button
                type="submit"
                disabled={composer.posting}
                disabledReason={
                  canSend || composer.posting
                    ? undefined
                    : composer.draft.length > COMMENT_MAX_LENGTH
                      ? `Keep it under ${COMMENT_MAX_LENGTH} characters.`
                      : 'Write a comment first.'
                }
              >
                {composer.posting ? 'Posting…' : reply ? 'Send reply' : 'Post comment'}
              </Button>
            </div>
          </form>
        )}
      </div>
      {deleting && (
        <ConfirmAction
          open
          title={'Delete ' + deleting.filename + '?'}
          body="It has not been sent to support yet, so it is removed for good."
          confirmLabel="Delete"
          busyLabel="Deleting…"
          busy={deleteBusy}
          onCancel={() => setDeleting(null)}
          onConfirm={() => void confirmDelete()}
        />
      )}
    </TooltipProvider>
  )
}
