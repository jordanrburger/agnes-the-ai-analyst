import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { sentenceWord, type StatusTone } from '../../patterns/statusWords'

export type ScheduleProposal = components['schemas']['ScheduleProposalOut']
export type ConfirmedProposal = components['schemas']['ConfirmScheduleProposalOut']

export function scheduleProposalsApi(api: ApiClient) {
  const path = (id: string) => ({ params: { path: { proposal_id: id } } })
  return {
    detail: (id: string): Promise<ScheduleProposal> =>
      unwrap(api.GET('/api/v1/schedule-proposals/{proposal_id}', path(id))),
    confirm: (id: string): Promise<ConfirmedProposal> =>
      unwrap(api.POST('/api/v1/schedule-proposals/{proposal_id}/confirm', path(id))),
    decline: (id: string): Promise<ScheduleProposal> =>
      unwrap(api.POST('/api/v1/schedule-proposals/{proposal_id}/decline', path(id))),
  }
}

export type ScheduleProposalsClient = ReturnType<typeof scheduleProposalsApi>

export function proposalErrorText(error: unknown): string {
  const detail = (error as { detail?: unknown } | null)?.detail
  if (detail && typeof detail === 'object' && 'message' in detail && detail.message) {
    return String(detail.message)
  }
  return 'Could not complete that action.'
}

export function agentSchedulesPath(proposal: Pick<ScheduleProposal, 'agent_id' | 'schedule_id'>) {
  const query = new URLSearchParams({ view: 'scheduled', open: proposal.agent_id })
  if (proposal.schedule_id) query.set('schedule', proposal.schedule_id)
  return `/agents?${query.toString()}`
}

const STATUS: Record<string, { label: string; tone: StatusTone }> = {
  pending: { label: 'Needs you', tone: 'needs-you' },
  created: { label: 'Created', tone: 'ready' },
  declined: { label: 'Declined', tone: 'stopped' },
  expired: { label: 'Expired', tone: 'stopped' },
}

export function proposalStatusBadge(status: string): { label: string; tone: StatusTone } {
  return STATUS[status] ?? { label: sentenceWord(status), tone: 'draft' }
}
