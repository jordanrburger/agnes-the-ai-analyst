import { blockersText } from '../share-dialog/outcome'
import type { AccessRequestItem } from './api'

type Outcome = AccessRequestItem['data_outcome']

const REFUSAL =
  "Needs data approval: the live data's service account may not serve this person. Ask an admin to add them to a group it may serve."

export function outcomeRefusal(outcome: Outcome): string | undefined {
  return outcome && !outcome.approvable ? REFUSAL : undefined
}

export function approveRefusal(request: AccessRequestItem): string | undefined {
  return outcomeRefusal(request.data_outcome)
}

export function blockedWarning(request: AccessRequestItem): string | undefined {
  const outcome = request.data_outcome
  if (!outcome?.approvable || outcome.data !== 'blocked') return undefined
  const text = blockersText(outcome.blockers ?? [])
  return text ? `Approving opens the document only. ${text}` : undefined
}

export function requestWarning(request: AccessRequestItem): string | undefined {
  return approveRefusal(request) ?? blockedWarning(request)
}
