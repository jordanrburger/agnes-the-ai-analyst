import type { ReactNode } from 'react'
import { isForbiddenError, isNotFoundError, loadFailureReason } from '../api/errorMessages'
import { stateAction } from './IndexBody'
import { StateView } from './StateView'

export interface FailedQuery {
  error?: unknown
  refetch: () => unknown
}

export interface LoadFailedProps {
  what: string
  query: FailedQuery
  reason?: string
  notFound?: ReactNode
  asRow?: { colSpan: number }
  size?: 'page' | 'inline'
}

function failedMessage(what: string, error: unknown, reason?: string): string {
  return `Couldn't load ${what}. ${reason ?? loadFailureReason(error)}`
}

export function pageLoadFailed(query: { error?: unknown; refetch?: () => unknown }): ReactNode {
  const { refetch } = query
  if (refetch) return <LoadFailed what="this page" query={{ error: query.error, refetch }} />
  if (isForbiddenError(query.error))
    return <StateView state="blocked" message="You don't have access to this page." />
  return <StateView state="failed" message={failedMessage('this page', query.error)} />
}

export function LoadFailed({ what, query, reason, notFound, asRow, size }: LoadFailedProps) {
  if (isNotFoundError(query.error))
    return (
      <>
        {notFound ?? (
          <StateView
            state="not_found"
            message={`Couldn't find ${what}. It may have been deleted.`}
            asRow={asRow}
            size={size}
          />
        )}
      </>
    )
  if (isForbiddenError(query.error))
    return (
      <StateView
        state="blocked"
        message={`You don't have access to ${what}.`}
        asRow={asRow}
        size={size}
      />
    )
  return (
    <StateView
      state="failed"
      message={failedMessage(what, query.error, reason)}
      action={stateAction('failed', undefined, undefined, () => void query.refetch())}
      asRow={asRow}
      size={size}
    />
  )
}
