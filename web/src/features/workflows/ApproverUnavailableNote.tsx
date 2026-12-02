import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { Note } from '../../patterns'
import { ApprovalConfirm } from './ApprovalDecision'
import { UNAVAILABLE_HEADING, UNAVAILABLE_NEXT, unavailableSentence } from './approvalModel'
import type { RunStep } from './types'
import { useApprovalDecision, type ApprovalRef } from './useApprovalDecision'

export interface UnavailableApproval {
  approval: ApprovalRef
  agentName: string | null
  reason: string | null
  attempt: string
}

function text(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value : null
}

export function unavailableApproval(steps: readonly RunStep[]): UnavailableApproval | null {
  for (const step of steps) {
    const detail = step.decision?.detail
    if (step.state !== 'waiting_for_approval' || !detail || typeof detail !== 'object') continue
    const fields = detail as Record<string, unknown>
    const id = text(fields.approval_id)
    const payloadHash = text(fields.payload_hash)
    if (fields.unavailable !== true || !id || !payloadHash) continue
    return {
      approval: { id, payload_hash: payloadHash, reason_required: false },
      agentName: text(fields.agent_name),
      reason: text(fields.reason),
      attempt: `${id}:${text(fields.attempt) ?? ''}`,
    }
  }
  return null
}

export function ApproverUnavailableNote({
  api,
  steps,
  refresh,
}: {
  api: ApiClient
  steps: readonly RunStep[]
  refresh: readonly (readonly unknown[])[]
}) {
  const [answered, setAnswered] = useState<string | null>(null)
  const stuck = unavailableApproval(steps)
  const decision = useApprovalDecision(api, refresh, () => setAnswered(stuck?.attempt ?? null))
  if (!stuck || stuck.attempt === answered) return null
  return (
    <>
      <Note
        tone="warn"
        heading={UNAVAILABLE_HEADING}
        details={stuck.reason ? { summary: 'Technical details', body: stuck.reason } : undefined}
        actions={[
          {
            label: 'Try again',
            onClick: () => decision.choose({ approval: stuck.approval, decision: 'retry' }),
          },
          {
            label: 'Hand to a person',
            onClick: () =>
              decision.choose({ approval: stuck.approval, decision: 'hand_to_person' }),
          },
        ]}
      >
        {`${unavailableSentence(stuck.agentName)} ${UNAVAILABLE_NEXT}`}
      </Note>
      <ApprovalConfirm decision={decision} open />
    </>
  )
}
