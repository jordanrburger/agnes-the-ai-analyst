import type { ReactNode } from 'react'
import { Badge, Button, Label, Link, Markdown, Textarea, TooltipProvider } from '@keboola/design'
import { FactList, StateView, type Fact } from '../../patterns'
import { fmtTime, issueRef, statusBadge, type IssueViewer } from './columns'
import type { IssueComment, IssueDetail } from './types'

export const COMMENT_MAX_LENGTH = 8000

const AUTHOR_KIND_LABELS: Record<string, string> = {
  reporter: 'Reporter',
  admin: 'Admin',
  support: 'Support',
}

export function issueDetailTitle(detail: IssueDetail | undefined): string {
  return detail ? issueRef(detail) + ' ' + detail.title : 'Report'
}

export function issueDetailSubtitle(detail: IssueDetail | undefined): string | undefined {
  if (!detail) return undefined
  const parts = ['Reported ' + fmtTime(detail.created_at)]
  if (detail.source_surface) parts.push(detail.source_surface)
  if (detail.last_activity_at) parts.push('last activity ' + fmtTime(detail.last_activity_at))
  const prefix = detail.external_key ? '#' + detail.number + ' · ' : ''
  return prefix + parts.join(' · ')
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
        <Link href={detail.page_url} target="_blank" rel="noopener noreferrer">
          {detail.page_url}
        </Link>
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
      value: <Link href={'/chat?session=' + encodeURIComponent(session)}>{session}</Link>,
    })
  }
  if (detail.resolved_at) {
    facts.push({
      label: 'Resolved',
      value: [detail.resolved_by, fmtTime(detail.resolved_at)].filter(Boolean).join(' · '),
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
  return comment.author_display_name || comment.author_email || comment.author_id || '—'
}

function CommentItem({ comment }: { comment: IssueComment }) {
  return (
    <li className="tw:flex tw:flex-col tw:gap-1">
      <div className="tw:flex tw:items-center tw:gap-2 tw:text-sm">
        <strong>{authorName(comment)}</strong>
        <Badge variant="tag">{AUTHOR_KIND_LABELS[comment.author_kind] ?? 'Other'}</Badge>
        <span className="tw:text-neutral-500">{fmtTime(comment.created_at)}</span>
      </div>
      <Markdown>{comment.body}</Markdown>
    </li>
  )
}

export interface IssueDetailSheetBodyProps {
  detail: IssueDetail | undefined
  loading: boolean
  error: string | null
  draft: string
  onDraftChange: (value: string) => void
  onSubmitComment: () => void
  posting: boolean
  viewer?: IssueViewer
  adminPanel?: ReactNode
}

export function IssueDetailSheetBody({
  detail,
  loading,
  error,
  draft,
  onDraftChange,
  onSubmitComment,
  posting,
  viewer = 'reporter',
  adminPanel,
}: IssueDetailSheetBodyProps) {
  if (error) return <StateView state="failed" message={'Failed to load: ' + error} />
  if (loading || !detail) return <StateView state="loading" message="Loading…" />

  const facts = contextFacts(detail)
  const errors = recentErrors(detail)
  const canPost = draft.trim() !== '' && !posting

  return (
    <TooltipProvider>
      <div className="tw:flex tw:flex-col tw:gap-6">
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          {detail.external_category && <Badge variant="tag">{detail.external_category}</Badge>}
          {statusBadge(detail, viewer)}
        </div>

        {detail.body ? (
          <Markdown>{detail.body}</Markdown>
        ) : (
          <p className="tw:text-neutral-500">No description.</p>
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
            <ul className="tw:flex tw:flex-col tw:gap-1 tw:font-mono tw:text-xs">
              {errors.map((line, index) => (
                <li key={index}>{line}</li>
              ))}
            </ul>
          </section>
        )}

        {detail.screenshot_path && (
          <section className="tw:flex tw:flex-col tw:gap-2">
            <h3 className="tw:text-sm tw:font-semibold">Screenshot</h3>
            <img
              src={'/api/issues/' + encodeURIComponent(detail.id) + '/screenshot'}
              alt={'Screenshot attached to ' + issueRef(detail)}
              className="tw:max-w-full tw:rounded"
            />
          </section>
        )}

        {adminPanel}

        <section className="tw:flex tw:flex-col tw:gap-3">
          <h3 className="tw:text-sm tw:font-semibold">
            Comments{detail.comments.length > 0 ? ' (' + detail.comments.length + ')' : ''}
          </h3>
          {detail.comments.length === 0 ? (
            <p className="tw:text-neutral-500">No comments yet.</p>
          ) : (
            <ul className="tw:flex tw:flex-col tw:gap-4">
              {detail.comments.map((comment) => (
                <CommentItem key={comment.id} comment={comment} />
              ))}
            </ul>
          )}
        </section>

        <form
          className="tw:flex tw:flex-col tw:gap-2"
          onSubmit={(event) => {
            event.preventDefault()
            if (canPost) onSubmitComment()
          }}
        >
          <Label htmlFor="issue-comment-draft">Add a comment</Label>
          <Textarea
            id="issue-comment-draft"
            value={draft}
            onValueChange={onDraftChange}
            placeholder="Add more detail, or answer a question…"
            maxLength={COMMENT_MAX_LENGTH}
          />
          <div>
            <Button type="submit" disabled={!canPost}>
              {posting ? 'Posting…' : viewer === 'admin' ? 'Send reply' : 'Post comment'}
            </Button>
          </div>
        </form>
      </div>
    </TooltipProvider>
  )
}
