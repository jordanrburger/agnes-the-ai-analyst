import type { ReactNode } from 'react'
import { ListRow, Timestamp } from '../../patterns'
import { useNarrow } from '../../patterns/useNarrow'
import type { AccessRequestItem } from './api'
import { requestWarning } from './requestOutcome'

const FULL = { display: 'block', whiteSpace: 'normal', overflowWrap: 'anywhere' } as const

export function RequestRow({
  request,
  name,
  actions,
}: {
  request: AccessRequestItem
  name: string
  actions: ReactNode
}) {
  const phone = useNarrow()
  const warning = requestWarning(request)
  const row = (
    <ListRow
      interactive={false}
      title={name}
      sub={
        <>
          {request.requester.name && request.requester.email ? `${request.requester.email} · ` : ''}
          <Timestamp value={request.created_at} />
          {request.message && <span style={FULL}>{request.message}</span>}
        </>
      }
      clamp={8}
      note={warning ? <span style={FULL}>{warning}</span> : undefined}
      noteTone="warning"
      action={phone ? undefined : actions}
    />
  )
  return phone ? (
    <div className="tw:flex tw:flex-col tw:gap-1">
      {row}
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">{actions}</div>
    </div>
  ) : (
    row
  )
}
