import { useState } from 'react'
import { ConfirmAction, pluralize } from '../../patterns'
import { AccessEndField } from '../artifact-detail/AccessEndField'
import { joinNames } from '../share-dialog/model'

export interface AllowTarget {
  people: { id: string; name: string; isNew: boolean }[]
  tables: { id: string; name: string }[]
  fingerprint: string
}

export interface DataApprovalWrite {
  approve_data: { user_id: string; ends_at: string | null }[]
  expected_tables: string
}

export function AllowData({
  target,
  busy,
  otherChanges,
  onClose,
  onAllow,
}: {
  target: AllowTarget
  busy: boolean
  otherChanges: boolean
  onClose: () => void
  onAllow: (write: DataApprovalWrite) => void
}) {
  const [endsAt, setEndsAt] = useState<string | null>(null)
  const names = joinNames(target.people.map((p) => p.name))
  const shares = target.people.some((p) => p.isNew)
  return (
    <ConfirmAction
      open
      title={
        target.people.length === 1
          ? `Allow ${names} the live data?`
          : `Allow ${pluralize(target.people.length, 'person', 'people')} the live data?`
      }
      body={`The service account may not serve ${names}. As an admin you can allow the data of this one artifact, in their own browser only: their agents, the CLI and other tools do not get it.`}
      confirmLabel={shares ? 'Share and allow data' : 'Allow data'}
      busyLabel="Saving…"
      busy={busy}
      tone="primary"
      onCancel={onClose}
      onConfirm={() =>
        onAllow({
          approve_data: target.people.map((p) => ({ user_id: p.id, ends_at: endsAt })),
          expected_tables: target.fingerprint,
        })
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
        <p className="tw:m-0">
          {target.tables.length === 0
            ? 'The live data reads no tables.'
            : `They can see everything the service account reads from ${pluralize(target.tables.length, 'table')}: ${joinNames(target.tables.map((t) => t.name))}. This includes any later change to these tables or views.`}
        </p>
        <p className="tw:m-0">
          It lasts as long as the share and stops when the artifact reads another table, its service
          account or its owner changes.
        </p>
        <AccessEndField target={`the data of ${names}`} endsAt={endsAt} onChange={setEndsAt} />
        {otherChanges && (
          <p className="tw:m-0">Your other changes in this dialog are saved at the same time.</p>
        )}
      </div>
    </ConfirmAction>
  )
}
