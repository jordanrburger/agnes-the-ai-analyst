import { AppLink, pluralize, Timestamp, type Column } from '../../patterns'
import { untilText } from '../artifact-detail/accessEnds'
import type { DataApproval } from './api'
import { personText, reasonText } from './copy'

export const approvalColumns: Column<DataApproval>[] = [
  {
    id: 'person',
    header: 'Person',
    cell: (row) => (
      <>
        <strong>{personText(row.person)}</strong>
        {row.person.name && <div className="index-cell-muted">{row.person.email}</div>}
      </>
    ),
  },
  {
    id: 'artifact',
    header: 'Artifact',
    cell: (row) =>
      row.artifact_title ? (
        <AppLink href={`/artifacts/${row.artifact_id}`}>{row.artifact_title}</AppLink>
      ) : (
        <span className="index-cell-muted">Not shared with you</span>
      ),
  },
  {
    id: 'data',
    compact: 'hide',
    header: 'Data',
    cell: (row) => (
      <>
        {personText(row.account)}
        <div
          className="index-cell-muted"
          title={row.tables.map((table) => table.name).join(', ') || undefined}
        >
          {pluralize(row.tables.length, 'table')}
        </div>
      </>
    ),
  },
  {
    id: 'allowed',
    compact: 'hide',
    header: 'Allowed by',
    cell: (row) => (
      <>
        {row.decided_by || 'Unknown'}
        <div className="index-cell-muted">
          <Timestamp value={row.decided_at} />
        </div>
      </>
    ),
  },
  {
    id: 'ends',
    compact: 'hide',
    header: 'Lasts',
    cell: (row) =>
      row.ends_at ? (
        <Timestamp value={row.ends_at} label={untilText(row.ends_at)} />
      ) : (
        'As long as the share'
      ),
  },
  {
    id: 'state',
    header: 'State',
    cell: (row) =>
      row.state === 'valid' ? (
        'Valid'
      ) : (
        <>
          <strong>Not valid</strong>
          <div className="index-cell-muted">{reasonText(row.reason)}</div>
        </>
      ),
  },
]
