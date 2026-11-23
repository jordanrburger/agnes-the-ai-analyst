import { blockersText } from '../share-dialog/outcome'
import type { AccessRequestItem } from './api'

const REFUSAL =
  "Needs data approval: the live data's service account may not serve this person. Ask an admin to add them to a group it may serve."

export function approveRefusal(request: AccessRequestItem): string | undefined {
  return request.data_outcome?.data === 'needs_data_approval' ? REFUSAL : undefined
}

export function blockedWarning(request: AccessRequestItem): string | undefined {
  if (request.data_outcome?.data !== 'blocked') return undefined
  const text = blockersText(request.data_outcome.blockers ?? [])
  return text ? `Approving opens the document only. ${text}` : undefined
}

export function requestNote(request: AccessRequestItem): string | undefined {
  return (
    [request.message, approveRefusal(request), blockedWarning(request)]
      .filter(Boolean)
      .join(' · ') || undefined
  )
}
