import type { ReactNode } from 'react'
import { Timestamp } from '../../patterns'
import { OutcomeText } from '../share-dialog/OutcomeNotes'
import { AccessRow } from './AccessRow'
import type { AccessRequestItem } from './api'
import { requestWarning } from './requestOutcome'

export function RequestRow({
  request,
  name,
  actions,
}: {
  request: AccessRequestItem
  name: string
  actions: ReactNode
}) {
  const warning = requestWarning(request)
  return (
    <AccessRow
      title={name}
      sub={
        <>
          {request.requester.name && request.requester.email ? `${request.requester.email} · ` : ''}
          <Timestamp value={request.created_at} />
          {request.message && (
            <span style={{ display: 'block', overflowWrap: 'anywhere' }}>{request.message}</span>
          )}
        </>
      }
      note={warning ? <OutcomeText line={{ text: warning, attention: true }} /> : undefined}
      actions={actions}
    />
  )
}
