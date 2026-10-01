import { KindGlyph, type Column } from '../../patterns'
import type { ShareRequestItem, VerificationRequestItem } from './types'

export const SHARE_REQUEST_COLUMNS: Column<ShareRequestItem>[] = [
  { id: 'agent', header: 'Agent', cell: (r) => r.resource_name },
  {
    id: 'requested_by',
    header: 'Requested by',
    className: 'mod-owner',
    cell: (r) => r.requested_by_email,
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
  { id: 'requested', header: 'Requested', className: 'mod-owner', cell: (r) => r.created_at },
]

export function shareRequestRowActions(
  r: ShareRequestItem,
  onApprove: (r: ShareRequestItem) => void,
  onReject: (r: ShareRequestItem) => void,
  approving: boolean,
  rejecting: boolean,
) {
  return (
    <div className="mod-share-actions">
      <button
        type="button"
        className="btn btn-secondary btn-sm"
        disabled={approving || rejecting}
        onClick={() => onApprove(r)}
      >
        Approve
      </button>
      <button
        type="button"
        className="btn btn-danger btn-sm"
        disabled={approving || rejecting}
        onClick={() => onReject(r)}
      >
        Reject
      </button>
    </div>
  )
}

export const VERIFICATION_REQUEST_COLUMNS: Column<VerificationRequestItem>[] = [
  { id: 'name', header: 'Name', cell: (e) => e.title || e.name },
  {
    id: 'type',
    header: 'Type',
    cell: (e) => <span className="mod-type">{e.type}</span>,
  },
  {
    id: 'owner',
    header: 'Owner',
    className: 'mod-owner',
    cell: (e) => e.owner_username || '—',
  },
  { id: 'submitted', header: 'Submitted', className: 'mod-owner', cell: (e) => e.created_at },
]

export function verificationRequestRowActions(e: VerificationRequestItem) {
  return (
    <a
      className="btn btn-secondary btn-sm"
      href={`/marketplace/flea/${e.id}?from=admin-moderation`}
    >
      Review &rarr;
    </a>
  )
}
