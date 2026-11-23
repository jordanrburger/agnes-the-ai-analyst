import { Timestamp } from '../../patterns'
import type { AccessRequestItem } from './api'
import { requestWarning } from './requestOutcome'

const FULL = { display: 'block', whiteSpace: 'normal', overflowWrap: 'anywhere' } as const

export function RequestSub({ request }: { request: AccessRequestItem }) {
  return (
    <>
      {request.requester.name && request.requester.email ? `${request.requester.email} · ` : ''}
      <Timestamp value={request.created_at} />
      {request.message && <span style={FULL}>{request.message}</span>}
    </>
  )
}

export function RequestWarning({ request }: { request: AccessRequestItem }) {
  const warning = requestWarning(request)
  return warning ? <span style={FULL}>{warning}</span> : null
}
