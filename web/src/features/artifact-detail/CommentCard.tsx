import { Badge, Button, Select } from '@keboola/design'
import { useState } from 'react'
import {
  AppLink,
  COMMENT_REACTIONS_HOST,
  CommentReactionsBar,
  type CommentReactions,
  Timestamp,
} from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import { resolveCommentImages } from './commentImages'
import type { CommentThread } from './api'
import {
  commentExpandable,
  commentHeading,
  commentMeta,
  commentPreview,
  commentStatusText,
  isDocument,
} from './comments'
import { TEXT_LINK } from '../../patterns/textLink'

export interface CommentCardProps {
  row: CommentThread
  canModerate: boolean
  reactions?: CommentReactions
  foldUrl: string | null | undefined
  reviewUrl: string | null | undefined
  liveVersions: number[]
  importedFirst?: boolean
  busy: boolean
  onAddressed: (version: number) => void
  onDismiss: () => void
  onReopen: () => void
  onWithdraw: () => void
}

export function CommentCard({
  row,
  canModerate,
  reactions,
  foldUrl,
  reviewUrl,
  liveVersions,
  importedFirst = false,
  busy,
  onAddressed,
  onDismiss,
  onReopen,
  onWithdraw,
}: CommentCardProps) {
  const [open, setOpen] = useState(false)
  const [version, setVersion] = useState(String(liveVersions[0] ?? ''))
  const isOpen = row.status === 'open' || !row.status
  return (
    <li className={`${COMMENT_REACTIONS_HOST} tw:flex tw:flex-col tw:gap-2 tw:border-b tw:py-3`}>
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <span className="tw:font-semibold tw:wrap-anywhere">{commentHeading(row)}</span>
        <Badge variant="pill" color="gray-inverse">
          {isDocument(row) ? 'document' : 'passage'}
        </Badge>
        <span className="tw:text-sm">{commentStatusText(row)}</span>
        <span className="tw:text-sm tw:text-muted-foreground">
          {commentMeta(row, importedFirst)} · <Timestamp value={row.created_at ?? null} />
        </span>
      </div>
      <p className="tw:m-0 tw:text-sm tw:wrap-anywhere">{commentPreview(row)}</p>
      {row.status_note && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">Note: {row.status_note}</p>
      )}
      {open && (
        <ProseBlock
          source={
            row.artifact_id
              ? resolveCommentImages(String(row.body ?? ''), row.artifact_id, row.id)
              : String(row.body ?? '')
          }
        />
      )}
      {reactions && <CommentReactionsBar reactions={reactions} />}
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        {commentExpandable(row) && (
          <Button
            variant="secondary"
            size="small"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
          >
            {open ? 'Hide' : 'Show full comment'}
          </Button>
        )}
        {!isDocument(row) && reviewUrl && (
          <AppLink
            href={`${reviewUrl}${row.version_number ? `?v=${row.version_number}` : ''}`}
            external
            className={TEXT_LINK}
          >
            Open on the page
          </AppLink>
        )}
        {canModerate && isOpen && foldUrl && (
          <AppLink href={`${foldUrl}&comment=${encodeURIComponent(row.id)}`}>
            Incorporate into a new version
          </AppLink>
        )}
        {canModerate && isOpen && liveVersions.length > 0 && (
          <>
            <Button
              variant="secondary"
              size="small"
              disabled={busy}
              disabledReason={version ? undefined : 'Pick a version first.'}
              onClick={() => onAddressed(Number(version))}
            >
              Mark addressed in
            </Button>
            <Select
              aria-label="Addressed in version"
              items={liveVersions.map((n) => ({ value: String(n), label: `v${n}` }))}
              value={version}
              onValueChange={(next) => next && setVersion(next)}
            />
          </>
        )}
        {canModerate && isOpen && (
          <Button variant="secondary" size="small" disabled={busy} onClick={onDismiss}>
            Dismiss
          </Button>
        )}
        {canModerate && !isOpen && (
          <Button variant="secondary" size="small" disabled={busy} onClick={onReopen}>
            Reopen
          </Button>
        )}
        {!canModerate && row.mine && isOpen && (
          <Button variant="secondary" size="small" disabled={busy} onClick={onWithdraw}>
            Withdraw
          </Button>
        )}
      </div>
    </li>
  )
}
