import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { sentenceWord, type StatusTone } from '../../patterns/statusWords'

export type ScheduleProposal = components['schemas']['ScheduleProposalOut']
export type ConfirmedProposal = components['schemas']['ConfirmScheduleProposalOut']
export type UndoneProposal = components['schemas']['UndoScheduleProposalOut']

export function scheduleProposalsApi(api: ApiClient) {
  const path = (id: string) => ({ params: { path: { proposal_id: id } } })
  return {
    detail: (id: string): Promise<ScheduleProposal> =>
      unwrap(api.GET('/api/v1/schedule-proposals/{proposal_id}', path(id))),
    confirm: (id: string): Promise<ConfirmedProposal> =>
      unwrap(api.POST('/api/v1/schedule-proposals/{proposal_id}/confirm', path(id))),
    decline: (id: string): Promise<ScheduleProposal> =>
      unwrap(api.POST('/api/v1/schedule-proposals/{proposal_id}/decline', path(id))),
    undo: (id: string): Promise<UndoneProposal> =>
      unwrap(api.POST('/api/v1/schedule-proposals/{proposal_id}/undo', path(id))),
  }
}

export type ScheduleProposalsClient = ReturnType<typeof scheduleProposalsApi>

type BlockedTool = { name?: unknown; source?: unknown; message?: unknown; remedy?: unknown }

function blockedToolsText(detail: object): string {
  const tools =
    'tools' in detail && Array.isArray(detail.tools) ? (detail.tools as BlockedTool[]) : []
  return tools
    .map((tool) => {
      const label = tool.source ? `${String(tool.source)}: ${String(tool.name)}` : String(tool.name)
      return [`${label}.`, tool.message, tool.remedy].filter(Boolean).map(String).join(' ')
    })
    .join(' ')
}

export function proposalErrorText(error: unknown): string {
  const detail = (error as { detail?: unknown } | null)?.detail
  if (detail && typeof detail === 'object' && 'message' in detail && detail.message) {
    const tools = blockedToolsText(detail)
    return tools ? `${String(detail.message)} ${tools}` : String(detail.message)
  }
  return 'Could not complete that action.'
}

export type ProposalAction = 'create' | 'update' | 'pause' | 'resume' | 'delete'

export const ACTIONS: Record<
  ProposalAction,
  {
    noun: string
    heading: string
    done: string
    button: string
    applied: string
    toast: string
    tone: StatusTone
  }
> = {
  create: {
    noun: 'New schedule',
    heading: 'proposes a new schedule',
    done: 'created a schedule',
    button: 'Create schedule',
    applied: 'Created',
    toast: 'Schedule created.',
    tone: 'ready',
  },
  update: {
    noun: 'Change schedule',
    heading: 'proposes a change to a schedule',
    done: 'changed a schedule',
    button: 'Apply change',
    applied: 'Changed',
    toast: 'Schedule changed.',
    tone: 'ready',
  },
  pause: {
    noun: 'Pause schedule',
    heading: 'proposes to pause a schedule',
    done: 'paused a schedule',
    button: 'Pause',
    applied: 'Paused',
    toast: 'Schedule paused.',
    tone: 'paused',
  },
  resume: {
    noun: 'Resume schedule',
    heading: 'proposes to resume a schedule',
    done: 'resumed a schedule',
    button: 'Resume',
    applied: 'Resumed',
    toast: 'Schedule resumed.',
    tone: 'ready',
  },
  delete: {
    noun: 'Delete schedule',
    heading: 'proposes to delete a schedule',
    done: 'deleted a schedule',
    button: 'Delete schedule',
    applied: 'Deleted',
    toast: 'Schedule deleted.',
    tone: 'stopped',
  },
}

export const actionOf = (proposal: Pick<ScheduleProposal, 'action'>): ProposalAction =>
  proposal.action in ACTIONS ? (proposal.action as ProposalAction) : 'create'

export const isActionable = (proposal: Pick<ScheduleProposal, 'status' | 'stale'>): boolean =>
  proposal.status === 'pending' && !proposal.stale

export const isUndoable = (proposal: Pick<ScheduleProposal, 'status' | 'undoable'>): boolean =>
  proposal.status === 'applied' && proposal.undoable === true

export const proposalHeading = (
  proposal: Pick<ScheduleProposal, 'action' | 'agent_name' | 'applied_in_turn'>,
): string => {
  const action = ACTIONS[actionOf(proposal)]
  return `${proposal.agent_name ?? 'Your agent'} ${proposal.applied_in_turn ? action.done : action.heading}`
}

export function agentSchedulesPath(proposal: Pick<ScheduleProposal, 'agent_id' | 'schedule_id'>) {
  const query = new URLSearchParams({ view: 'scheduled', open: proposal.agent_id })
  if (proposal.schedule_id) query.set('schedule', proposal.schedule_id)
  return `/agents?${query.toString()}`
}

export const agentPath = (proposal: Pick<ScheduleProposal, 'agent_id'>) =>
  `/agents?${new URLSearchParams({ open: proposal.agent_id }).toString()}`

const STATUS: Record<string, { label: string; tone: StatusTone }> = {
  pending: { label: 'Needs you', tone: 'needs-you' },
  declined: { label: 'Declined', tone: 'stopped' },
  expired: { label: 'Expired', tone: 'stopped' },
  superseded: { label: 'Superseded', tone: 'stopped' },
  undone: { label: 'Undone', tone: 'stopped' },
}

export function proposalStatusBadge(
  proposal: Pick<ScheduleProposal, 'status' | 'action' | 'stale'>,
): { label: string; tone: StatusTone } {
  if (proposal.status === 'applied') {
    const done = ACTIONS[actionOf(proposal)]
    return { label: done.applied, tone: done.tone }
  }
  if (proposal.status === 'pending' && proposal.stale)
    return { label: 'Out of date', tone: 'stopped' }
  return STATUS[proposal.status] ?? { label: sentenceWord(proposal.status), tone: 'draft' }
}
