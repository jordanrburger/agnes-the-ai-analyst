import { AppLink } from '../../patterns/AppLink'
import { ButtonInline } from '@keboola/design'
import { StatusMark, Timestamp } from '../../patterns'
import type { AdminAgentPendingShare, AdminAgentRow, SharePreview } from './types'
import { pluralize } from '../../patterns/pluralize'
import { DELETED_USER_LABEL } from '../../patterns/personLabel'

export function firstName(name: string | null | undefined): string {
  const first = (name ?? '').trim().split(/\s+/)[0]
  return first || 'the owner'
}

export function ownerLabel(row: AdminAgentRow): string {
  if (row.owner_state === 'missing') return DELETED_USER_LABEL
  if (row.owner_state === 'unknown') return 'Owner unknown'
  return row.owner_name || row.owner_email || 'The owner'
}

export function ownerShortName(row: AdminAgentRow): string {
  if (row.owner_state === 'missing' || row.owner_state === 'unknown') return 'the owner'
  return firstName(row.owner_name)
}

export function requesterDeleted(row: AdminAgentRow, request: AdminAgentPendingShare): boolean {
  return (
    request.requested_by_deleted === true ||
    (request.requested_by_owner === true && row.owner_state === 'missing')
  )
}

export function pendingRequesterName(row: AdminAgentRow, request: AdminAgentPendingShare): string {
  if (requesterDeleted(row, request)) return DELETED_USER_LABEL
  return request.requested_by_owner
    ? ownerLabel(row)
    : request.requested_by_email || ownerLabel(row)
}

export function groupLabel(request: Pick<AdminAgentPendingShare, 'group' | 'is_everyone'>): string {
  return request.is_everyone ? 'everyone' : request.group
}

export interface PendingActions {
  busy: boolean
  onApprove: (row: AdminAgentRow, request: AdminAgentPendingShare, preview?: SharePreview) => void
  onDecline: (row: AdminAgentRow, request: AdminAgentPendingShare) => void
}

/** One owner request to share an agent, as a pointer: the decision is made
    on the Requests tab, where what the group would get is laid out. Stacks
    its own content so it stays readable in a narrow column. */
export function PendingBlock({
  row,
  request,
}: {
  row: AdminAgentRow
  request: AdminAgentPendingShare
}) {
  const target = groupLabel(request)
  const asker = pendingRequesterName(row, request)
  return (
    <div
      className="tw:flex tw:min-w-52 tw:flex-col tw:gap-2 tw:rounded-md tw:border tw:border-border tw:bg-warning/10 tw:p-2"
      data-testid="pending-request"
    >
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-2 tw:gap-y-1 tw:text-sm tw:font-medium">
        <span>
          {target.charAt(0).toUpperCase() + target.slice(1)}
          {typeof request.member_count === 'number'
            ? ` · ${pluralize(request.member_count, 'person', 'people')}`
            : ''}
        </span>
        {row.status !== 'ready' && <StatusMark tone="draft" />}
      </div>
      <small className="tw:text-muted-foreground">
        Asked by {asker}
        {request.created_at && (
          <>
            {' · '}
            <Timestamp value={request.created_at} />
          </>
        )}
      </small>
      <ButtonInline asChild variant="link">
        <AppLink
          href={`/admin/agents/requests#request-${request.request_id}`}
          aria-label={`Review request to share “${row.name}” with ${target}`}
        >
          Review request
        </AppLink>
      </ButtonInline>
    </div>
  )
}
