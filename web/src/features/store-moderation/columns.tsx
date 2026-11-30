import { Badge } from '@keboola/design'
import { KindGlyph, RowActions, type Column } from '../../patterns'
import { personLabel } from '../../patterns/personLabel'
import type { ShareRequestItem, VerificationRequestItem } from './types'

export const SHARE_REQUEST_COLUMNS: Column<ShareRequestItem>[] = [
  { id: 'agent', header: 'Agent', cell: (r) => r.resource_name },
  {
    id: 'requested_by',
    header: 'Requested by',
    cell: (r) =>
      personLabel({
        id: r.requested_by,
        email: r.requested_by_email,
        deleted: r.requested_by_deleted === true,
      }),
  },
  {
    id: 'share_with',
    header: 'Share with',
    cell: (r) => (
      <>
        <span className="ds-groupglyph" role="img" aria-label="Group">
          <KindGlyph kind="group" />
        </span>
        {r.requested_group_name}
      </>
    ),
  },
  { id: 'requested', header: 'Requested', cell: (r) => r.created_at },
]

export function shareRequestRowActions(
  r: ShareRequestItem,
  onApprove: (r: ShareRequestItem) => void,
  onReject: (r: ShareRequestItem) => void,
  approving: boolean,
  rejecting: boolean,
) {
  const busy = approving || rejecting
  return (
    <RowActions
      actions={[
        { label: 'Approve', disabled: busy, onClick: () => onApprove(r) },
        { label: 'Reject', tone: 'danger', disabled: busy, onClick: () => onReject(r) },
      ]}
    />
  )
}

const capitalize = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

export const VERIFICATION_REQUEST_COLUMNS: Column<VerificationRequestItem>[] = [
  { id: 'name', header: 'Name', cell: (e) => e.title || e.name },
  {
    id: 'type',
    header: 'Type',
    cell: (e) => (
      <Badge variant="pill" color="gray-inverse">
        {capitalize(e.type)}
      </Badge>
    ),
  },
  { id: 'owner', header: 'Owner', cell: (e) => e.owner_username || '—' },
  { id: 'submitted', header: 'Submitted', cell: (e) => e.created_at },
]

export function verificationRequestRowActions(e: VerificationRequestItem) {
  return (
    <RowActions
      actions={[{ label: 'Review →', href: `/marketplace/flea/${e.id}?from=admin-moderation` }]}
    />
  )
}
