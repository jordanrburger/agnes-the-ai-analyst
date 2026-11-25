import { blockersText } from '../share-dialog/outcome'
import type { AccessRequestItem } from './api'

export type RequestOutcome = AccessRequestItem['data_outcome']
type WithOutcome = { data_outcome?: RequestOutcome }

const REFUSAL =
  "Needs data approval: the live data's service account may not serve this person. An admin can allow them the data in Share on the open artifact, where that is turned on, or add them to a group it may serve."

export function outcomeRefusal(outcome: RequestOutcome): string | undefined {
  return outcome && !outcome.approvable ? REFUSAL : undefined
}

export function approveRefusal(request: WithOutcome): string | undefined {
  return outcomeRefusal(request.data_outcome)
}

export function blockedWarning(request: WithOutcome): string | undefined {
  const outcome = request.data_outcome
  if (!outcome?.approvable || outcome.data !== 'blocked') return undefined
  const text = blockersText(outcome.blockers ?? [])
  return text ? `Approving opens the artifact without the data. ${text}` : undefined
}

export function requestWarning(request: WithOutcome): string | undefined {
  return approveRefusal(request) ?? blockedWarning(request)
}
