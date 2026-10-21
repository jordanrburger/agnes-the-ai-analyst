import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { toast } from '../../../../patterns/toast'
import { DetailPage, StateView } from '../../../../patterns'
import { improvementApi } from '../../../../features/improvement/api'
import { DecisionDialog } from '../../../../features/improvement/DecisionDialog'
import { EditStatementDialog } from '../../../../features/improvement/EditStatementDialog'
import { MergeDialog } from '../../../../features/improvement/MergeDialog'
import { mergeMessage, mergeTargets } from '../../../../features/improvement/merge'
import { statementEditMessage } from '../../../../features/improvement/edit-statement'
import {
  errorCode,
  PROPOSAL_EVALUATING,
  PROPOSAL_NOT_OPEN,
  PROPOSAL_NOT_REEVALUABLE,
  refreshAfterDecision,
  STATEMENT_CHANGED,
} from '../../../../features/improvement/decide'
import { RejectDialog } from '../../../../features/improvement/RejectDialog'
import { itemPath, proposalPath } from '../../../../features/improvement/paths'
import {
  type ProposalHandlers,
  proposalAside,
  proposalHeader,
  proposalNotes,
  proposalSections,
} from '../../../../features/improvement/proposal-sections'
import { PromoteDialog } from '../../../../features/improvement/PromoteDialog'
import { RetargetDialog } from '../../../../features/improvement/RetargetDialog'
import type {
  DecisionBody,
  MergeBody,
  PromoteBody,
  RetargetBody,
  StatementEditBody,
} from '../../../../features/improvement/types'

export const Route = createFileRoute('/admin/improvement/proposals/$proposal_id')({
  component: ProposalRoute,
})

type Dialog = 'approve' | 'reject' | 'edit' | 'retarget' | 'promote' | 'merge' | null

function ProposalRoute() {
  const { proposal_id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()
  const queryClient = useQueryClient()
  const [dialog, setDialog] = useState<Dialog>(null)

  const queryKey = ['improvement', 'proposal', proposal_id]
  const proposal = useQuery({ queryKey, queryFn: () => client.proposal(proposal_id) })
  const targetId = proposal.data?.target_id ?? null
  const gap = proposal.data?.target_kind === 'source_gap'
  const current = useQuery({
    queryKey: ['improvement', 'item', targetId],
    queryFn: () => client.item(targetId ?? ''),
    enabled: targetId !== null && proposal.data?.target_kind === 'memory',
  })
  const domains = useQuery({ queryKey: ['improvement', 'domains'], queryFn: client.domains })
  const audiences = useQuery({ queryKey: ['improvement', 'audiences'], queryFn: client.audiences })
  const waiting = useQuery({
    queryKey: ['improvement', 'proposals', 'open'],
    queryFn: () => client.proposals({ status: 'open' }),
    enabled: dialog === 'merge',
  })

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['improvement'] })
  const failed = (what: string) => (error: Error) => {
    if (errorCode(error) === PROPOSAL_NOT_OPEN) {
      toast('Someone decided this proposal already. Showing its current state.', 'error')
      setDialog(null)
      void refresh()
      return
    }
    if (errorCode(error) === PROPOSAL_NOT_REEVALUABLE) {
      toast(
        'The checks are already running or the proposal was decided. Showing its current state.',
        'error',
      )
      void refresh()
      return
    }
    if (errorCode(error) === STATEMENT_CHANGED) {
      toast('Someone edited this statement meanwhile. Showing the latest.', 'error')
      setDialog(null)
      void refresh()
      return
    }
    if (errorCode(error) === PROPOSAL_EVALUATING) {
      toast('The checks are running. Edit the statement when they finish.', 'error')
      setDialog(null)
      void refresh()
      return
    }
    toast(`${what}: ${errorCode(error)}`, 'error')
  }

  const decide = useMutation({
    mutationFn: (body: DecisionBody) => client.decide(proposal_id, body),
    onSuccess: (result) => {
      setDialog(null)
      toast(
        result.proposal.status === 'applied'
          ? 'Approved and applied.'
          : gap
            ? 'Dismissed.'
            : 'Rejected.',
        'success',
      )
      void refreshAfterDecision(queryClient)
      if (result.item) void navigate({ to: itemPath(result.item.id) })
    },
    onError: failed('Could not save the decision'),
  })
  const requeue = useMutation({
    mutationFn: () => client.requeueChecks(proposal_id),
    onSuccess: () => {
      toast('Checks queued. The next check run evaluates it again.', 'success')
      return refresh()
    },
    onError: failed('Could not queue the checks'),
  })
  const editStatement = useMutation({
    mutationFn: (body: StatementEditBody) => client.editStatement(proposal_id, body),
    onSuccess: (result) => {
      setDialog(null)
      toast(statementEditMessage(result.checks), 'success')
      void refresh()
    },
    onError: failed('Could not save the statement'),
  })
  const retarget = useMutation({
    mutationFn: (body: RetargetBody) => client.retarget(proposal_id, body),
    onSuccess: (created) => {
      setDialog(null)
      toast('Moved to memory.', 'success')
      void refresh()
      void navigate({ to: proposalPath(created.id) })
    },
    onError: failed('Could not move it to memory'),
  })
  const promote = useMutation({
    mutationFn: (body: PromoteBody) => client.promote(proposal_id, body),
    onSuccess: (promoted) => {
      setDialog(null)
      toast('Promoted. It now waits in Review.', 'success')
      void refresh()
      if (promoted.id !== proposal_id) void navigate({ to: proposalPath(promoted.id) })
    },
    onError: failed('Could not promote it'),
  })

  const merge = useMutation({
    mutationFn: ({ keepId, body }: { keepId: string; body: MergeBody }) =>
      client.merge(keepId, body),
    onSuccess: (result) => {
      setDialog(null)
      toast(mergeMessage(result.checks), 'success')
      void refresh()
      void navigate({ to: proposalPath(result.proposal.id) })
    },
    onError: failed('Could not merge the proposals'),
  })

  const handlers: ProposalHandlers = {
    isAdmin: bootstrap.user.is_admin,
    approve: () => setDialog('approve'),
    reject: () => setDialog('reject'),
    requeue: () => {
      if (!requeue.isPending) requeue.mutate()
    },
    edit: () => setDialog('edit'),
    retarget: () => setDialog('retarget'),
    promote: () => setDialog('promote'),
    merge: () => setDialog('merge'),
  }

  return (
    <DetailPage
      query={proposal}
      header={(p) => proposalHeader(p, handlers, domains.data ?? [])}
      notes={(p) => proposalNotes(p, domains.data ?? [], handlers)}
      sections={(p) =>
        proposalSections(p, {
          client,
          current: current.data ?? null,
          isAdmin: bootstrap.user.is_admin,
        })
      }
      aside={(p) => proposalAside(p, domains.data ?? [])}
      loading="Loading proposal"
      failed={<StateView state="failed" message="Failed to load this proposal." />}
      notFound={<StateView state="not_found" message="This proposal no longer exists." />}
    >
      {proposal.data && (
        <>
          <DecisionDialog
            open={dialog === 'approve'}
            proposal={proposal.data}
            domains={domains.data ?? []}
            audiences={audiences.data ?? []}
            busy={decide.isPending}
            onCancel={() => setDialog(null)}
            onApprove={(body) => decide.mutate(body)}
          />
          {dialog === 'edit' && (
            <EditStatementDialog
              proposal={proposal.data}
              busy={editStatement.isPending}
              canDiscardOriginal={bootstrap.user.is_admin}
              onCancel={() => setDialog(null)}
              onSave={(body) => editStatement.mutate(body)}
            />
          )}
          {dialog === 'merge' && (
            <MergeDialog
              proposal={proposal.data}
              targets={waiting.data ? mergeTargets(proposal.data, waiting.data) : undefined}
              busy={merge.isPending}
              onCancel={() => setDialog(null)}
              onMerge={(keepId, body) => merge.mutate({ keepId, body })}
            />
          )}
          {proposal.data.target_kind === 'source_gap' && (
            <PromoteDialog
              open={dialog === 'promote'}
              proposal={proposal.data}
              domains={domains.data ?? []}
              busy={promote.isPending}
              onCancel={() => setDialog(null)}
              onPromote={(body) => promote.mutate(body)}
            />
          )}
          {proposal.data.target_kind === 'semantic_model' && (
            <RetargetDialog
              open={dialog === 'retarget'}
              proposal={proposal.data}
              domains={domains.data ?? []}
              busy={retarget.isPending}
              onCancel={() => setDialog(null)}
              onMove={(body) => retarget.mutate(body)}
            />
          )}
        </>
      )}
      <RejectDialog
        open={dialog === 'reject'}
        gap={gap}
        busy={decide.isPending}
        onCancel={() => setDialog(null)}
        onConfirm={(note) => decide.mutate({ decision: 'reject', note })}
      />
    </DetailPage>
  )
}
