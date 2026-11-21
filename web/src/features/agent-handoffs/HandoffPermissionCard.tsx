import { ToolCallApproval, type ToolCallApprovalStatus } from '@keboola/design'
import { Hand } from '@keboola/design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { ApiError } from '../../api/errors'
import { AgentHandoffRoute, ChatCardEyebrow } from '../../patterns'
import { handoffKeys, type HandoffPermission, type HandoffsApi } from './api'
import { permissionOutcome } from './chainStatus'

const DECIDE_FAILED = 'Couldn’t save your answer. Try again.'
const SENDER_FULL =
  'This agent already has as much handed-off work running as it may. Allow this once some of it finishes.'
const readsGoal = (owner: string) => `${owner} can read this goal.`

const senderFull = (error: unknown) =>
  error instanceof ApiError &&
  typeof error.detail === 'object' &&
  error.detail !== null &&
  'code' in error.detail &&
  error.detail.code === 'handoff_limit_open'

const STATUS: Readonly<Record<string, ToolCallApprovalStatus>> = {
  awaiting_permission: 'pending',
  denied: 'rejected',
  cancelled: 'cancelled',
}

type Decision = 'approve' | 'reject'

export const HandoffPermissionCard = ({
  handoffId,
  permission,
  api,
}: {
  handoffId: string
  permission: HandoffPermission
  api: HandoffsApi
}) => {
  const queryClient = useQueryClient()
  const [state, setState] = useState(permission.state)
  useEffect(() => setState(permission.state), [permission.state])
  const [pending, setPending] = useState<Decision | null>(null)
  const [error, setError] = useState('')
  const decide = (allow: boolean) => {
    setPending(allow ? 'approve' : 'reject')
    setError('')
    ;(allow ? api.allow(handoffId) : api.deny(handoffId)).then(
      (outcome) => {
        setPending(null)
        setState(outcome.state)
        void queryClient.invalidateQueries({ queryKey: handoffKeys.all })
      },
      (failure: unknown) => {
        setPending(null)
        setError(senderFull(failure) ? SENDER_FULL : DECIDE_FAILED)
      },
    )
  }
  const status = STATUS[state] ?? 'approved'
  const { from_agent: fromAgent, to_agent: toAgent, other_owner: otherOwner } = permission
  if (status !== 'pending') {
    return (
      <ToolCallApproval
        status={status}
        density="record"
        title={permissionOutcome(state, fromAgent, toAgent)}
      />
    )
  }
  return (
    <ToolCallApproval
      status="pending"
      eyebrow={
        <ChatCardEyebrow
          icon={<Hand aria-hidden />}
        >{`${fromAgent} needs your OK`}</ChatCardEyebrow>
      }
      approveLabel="Allow"
      rejectLabel="Don’t allow"
      pendingAction={pending}
      error={error || undefined}
      onApprove={() => decide(true)}
      onReject={() => decide(false)}
    >
      <AgentHandoffRoute
        from={{
          id: permission.from_agent_id ?? fromAgent,
          name: fromAgent,
          owner: permission.from_agent_owner,
        }}
        to={{ id: permission.to_agent_id ?? toAgent, name: toAgent, owner: otherOwner }}
        goal={permission.goal}
        note={otherOwner ? readsGoal(otherOwner) : undefined}
      />
    </ToolCallApproval>
  )
}
