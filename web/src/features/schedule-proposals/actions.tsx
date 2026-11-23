import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { useAgentConversationHost } from '../agent-conversation/host'
import { toast } from '../../patterns/toast'
import {
  ACTIONS,
  actionOf,
  isActionable,
  proposalErrorText,
  type ScheduleProposal,
  type ScheduleProposalsClient,
} from './api'

export interface ProposalHeaderActions {
  primaryAction?: ReactNode
  secondaryAction?: ReactNode
}

export function useProposalMutations(client: ScheduleProposalsClient) {
  const queryClient = useQueryClient()
  const host = useAgentConversationHost()
  const settle = (agentId?: string) => {
    void queryClient.invalidateQueries({ queryKey: ['schedule-proposals'] })
    void queryClient.invalidateQueries({ queryKey: ['agent-schedules'] })
    void queryClient.invalidateQueries({ queryKey: ['agents-index'] })
    if (agentId) host?.onSchedulesChanged(agentId)
  }

  const confirm = useMutation({
    mutationFn: (proposal: ScheduleProposal) => client.confirm(proposal.id),
    onSuccess: (result) => {
      toast.success(
        result.applied
          ? ACTIONS[actionOf(result.proposal)].toast
          : 'This proposal was already confirmed.',
      )
    },
    onError: (error: unknown) => toast.error(proposalErrorText(error)),
    onSettled: (_result, _error, proposal) => settle(proposal.agent_id),
  })
  const decline = useMutation({
    mutationFn: (proposal: ScheduleProposal) => client.decline(proposal.id),
    onSuccess: () => toast.success('Proposal declined. Nothing was changed.'),
    onError: (error: unknown) => toast.error(proposalErrorText(error)),
    onSettled: (_result, _error, proposal) => settle(proposal.agent_id),
  })
  return { confirm, decline, busy: confirm.isPending || decline.isPending }
}

export function useProposalActions(
  client: ScheduleProposalsClient,
  row: ScheduleProposal | undefined,
  size?: 'small',
): ProposalHeaderActions {
  const { confirm, decline, busy } = useProposalMutations(client)
  if (!row || !isActionable(row)) return {}
  const action = ACTIONS[actionOf(row)]
  return {
    primaryAction: (
      <Button
        type="button"
        variant={row.action === 'delete' ? 'danger' : 'primary'}
        size={size}
        disabled={busy}
        onClick={() => confirm.mutate(row)}
      >
        {action.button}
      </Button>
    ),
    secondaryAction: (
      <Button
        type="button"
        variant="secondary"
        size={size}
        disabled={busy}
        onClick={() => decline.mutate(row)}
      >
        Decline
      </Button>
    ),
  }
}
