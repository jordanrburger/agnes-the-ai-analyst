import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { toast } from '../../patterns/toast'
import { proposalErrorText, type ScheduleProposal, type ScheduleProposalsClient } from './api'

export interface ProposalHeaderActions {
  primaryAction?: ReactNode
  secondaryAction?: ReactNode
}

export function useProposalActions(
  client: ScheduleProposalsClient,
  row: ScheduleProposal | undefined,
): ProposalHeaderActions {
  const queryClient = useQueryClient()
  const settle = () => queryClient.invalidateQueries({ queryKey: ['schedule-proposals'] })

  const confirm = useMutation({
    mutationFn: (id: string) => client.confirm(id),
    onSuccess: (result) => {
      toast.success(result.created ? 'Schedule created.' : 'This proposal was already confirmed.')
    },
    onError: (error: unknown) => toast.error(proposalErrorText(error)),
    onSettled: settle,
  })
  const decline = useMutation({
    mutationFn: (id: string) => client.decline(id),
    onSuccess: () => toast.success('Proposal declined. Nothing was scheduled.'),
    onError: (error: unknown) => toast.error(proposalErrorText(error)),
    onSettled: settle,
  })

  if (!row || row.status !== 'pending') return {}
  const busy = confirm.isPending || decline.isPending
  return {
    primaryAction: (
      <Button
        type="button"
        variant="primary"
        disabled={busy}
        onClick={() => confirm.mutate(row.id)}
      >
        Create schedule
      </Button>
    ),
    secondaryAction: (
      <Button
        type="button"
        variant="secondary"
        disabled={busy}
        onClick={() => decline.mutate(row.id)}
      >
        Decline
      </Button>
    ),
  }
}
