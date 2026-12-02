import { AppLink } from '../../patterns/AppLink'
import { StatusMark } from '../../patterns/StatusMark'
import { Timestamp } from '../../patterns/Timestamp'
import type { PackageAccessRequest } from './api'

type Shown = Pick<
  PackageAccessRequest,
  | 'status'
  | 'requested_at'
  | 'decided_at'
  | 'receiver_request_id'
  | 'status_url'
  | 'decision_note'
  | 'form_url'
>

const WORDS: Record<string, string> = {
  pending: 'Requested',
  opened: 'Request opened',
  declined: 'Declined',
}

export function RequestStateLine({ request }: { request: Shown }) {
  const word = WORDS[request.status]
  const at = request.status === 'declined' ? request.decided_at : request.requested_at
  if (!word) return null
  return (
    <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-3 tw:text-sm tw:text-muted-foreground">
      <span>
        {request.status === 'declined' ? <StatusMark tone="stopped" label={word} /> : word}
        {at ? (
          <>
            {' · '}
            <Timestamp value={at} />
          </>
        ) : null}
      </span>
      {request.receiver_request_id ? <span>Request {request.receiver_request_id}</span> : null}
      {request.status_url ? (
        <AppLink href={request.status_url} external>
          Status
        </AppLink>
      ) : null}
      {request.status === 'opened' && request.form_url ? (
        <AppLink href={request.form_url} external>
          Open request form
        </AppLink>
      ) : null}
      {request.status === 'declined' && request.decision_note ? (
        <span>{request.decision_note}</span>
      ) : null}
    </span>
  )
}
