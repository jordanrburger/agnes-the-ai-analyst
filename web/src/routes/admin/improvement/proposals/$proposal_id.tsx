import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { ApiError } from '../../../../api/errors'
import { toast } from '../../../../patterns/toast'
import { ConfirmAction, DetailPage, StateView } from '../../../../patterns'
import { canOpenAccess } from '../../../../features/improvement/access'
import { improvementApi } from '../../../../features/improvement/api'
import { DecisionDialog } from '../../../../features/improvement/DecisionDialog'
import { NoteField } from '../../../../features/improvement/NoteField'
import { itemPath, proposalPath } from '../../../../features/improvement/paths'
import {
  proposalAside,
  proposalHeader,
  proposalNotes,
  proposalSections,
} from '../../../../features/improvement/proposal-sections'
import { PromoteDialog } from '../../../../features/improvement/PromoteDialog'
import { RetargetDialog } from '../../../../features/improvement/RetargetDialog'
import type {
  DecisionBody,
  PromoteBody,
  RetargetBody,
} from '../../../../features/improvement/types'

export const Route = createFileRoute('/admin/improvement/proposals/$proposal_id')({
  component: ProposalRoute,
})

type Dialog = 'approve' | 'reject' | 'retarget' | 'promote' | null

function errorCode(error: Error): string {
  if (error instanceof ApiError && error.detail && typeof error.detail === 'object') {
    const code = (error.detail as { error?: unknown }).error
    if (typeof code === 'string') return code
  }
  return error.message
}

function ProposalRoute() {
  const { proposal_id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()
  const queryClient = useQueryClient()
  const [dialog, setDialog] = useState<Dialog>(null)
  const [rejectNote, setRejectNote] = useState('')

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

  const refresh = () => queryClient.invalidateQueries({ queryKey: ['improvement'] })
  const failed = (what: string) => (error: Error) => {
    if (errorCode(error) === 'proposal_not_open') {
      toast('Someone decided this proposal already. Showing its current state.', 'error')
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
      setRejectNote('')
      toast(
        result.proposal.status === 'applied'
          ? 'Approved and applied.'
          : gap
            ? 'Dismissed.'
            : 'Rejected.',
        'success',
      )
      void refresh()
      void queryClient.invalidateQueries({ queryKey: ['metrics', 'waiting'] })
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

  return (
    <DetailPage
      query={proposal}
      header={(p) =>
        proposalHeader(p, {
          isAdmin: bootstrap.user.is_admin,
          approve: () => setDialog('approve'),
          reject: () => setDialog('reject'),
          requeue: () => requeue.mutate(),
          retarget: () => setDialog('retarget'),
          promote: () => setDialog('promote'),
        })
      }
      notes={(p) => proposalNotes(p, domains.data ?? [], canOpenAccess(bootstrap.user))}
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
      <ConfirmAction
        open={dialog === 'reject'}
        title={gap ? 'Dismiss this source gap?' : 'Reject this proposal?'}
        body={
          gap
            ? 'Nothing reaches Review. The gap and its evidence stay, marked dismissed.'
            : 'Nothing changes in memory. The proposal and its evidence stay, marked rejected.'
        }
        confirmLabel={gap ? 'Dismiss' : 'Reject'}
        busyLabel={gap ? 'Dismissing…' : 'Rejecting…'}
        busy={decide.isPending}
        tone="danger"
        onCancel={() => setDialog(null)}
        onConfirm={() => decide.mutate({ decision: 'reject', note: rejectNote.trim() || null })}
      >
        <NoteField
          id="imp-reject-note"
          label="Note (optional)"
          value={rejectNote}
          onChange={setRejectNote}
          disabled={decide.isPending}
        />
      </ConfirmAction>
    </DetailPage>
  )
}
