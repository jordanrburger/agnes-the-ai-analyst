import { Button, ButtonInline } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useEffect, useRef } from 'react'
import { useAgentConversationHost } from '../agent-conversation/host'
import { toast } from '../../patterns/toast'
import {
  ACTIONS,
  actionOf,
  isActionable,
  isUndoable,
  proposalErrorText,
  type ScheduleProposal,
  type ScheduleProposalsClient,
} from './api'

export interface ProposalHeaderActions {
  primaryAction?: ReactNode
  secondaryAction?: ReactNode
  undoAction?: ReactNode
}

export function useAppliedRefresh(row: ScheduleProposal | undefined) {
  const queryClient = useQueryClient()
  const currentHost = useAgentConversationHost()
  const host = useRef(currentHost)
  host.current = currentHost
  const agentId = row?.status === 'applied' && row.applied_in_turn ? row.agent_id : null
  useEffect(() => {
    if (!agentId) return
    void queryClient.invalidateQueries({ queryKey: ['agent-schedules'] })
    void queryClient.invalidateQueries({ queryKey: ['agents-index'] })
    host.current?.onSchedulesChanged(agentId)
  }, [agentId, queryClient])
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
  const undo = useMutation({
    mutationFn: (proposal: ScheduleProposal) => client.undo(proposal.id),
    onSuccess: (result) => {
      toast.success(result.undone ? 'Change undone.' : 'This change was already undone.')
    },
    onError: (error: unknown) => toast.error(proposalErrorText(error)),
    onSettled: (_result, _error, proposal) => settle(proposal.agent_id),
  })
  return {
    confirm,
    decline,
    undo,
    busy: confirm.isPending || decline.isPending || undo.isPending,
  }
}

export function useProposalActions(
  client: ScheduleProposalsClient,
  row: ScheduleProposal | undefined,
  size?: 'small',
): ProposalHeaderActions {
  const { confirm, decline, undo, busy } = useProposalMutations(client)
  if (row && isUndoable(row)) {
    return {
      secondaryAction: (
        <Button
          type="button"
          variant="secondary"
          size={size}
          disabled={busy}
          onClick={() => undo.mutate(row)}
        >
          Undo
        </Button>
      ),
      undoAction: (
        <ButtonInline
          color="link"
          disabled={busy}
          title="Put the schedule back as it was before this change."
          onClick={() => undo.mutate(row)}
        >
          Undo
        </ButtonInline>
      ),
    }
  }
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
