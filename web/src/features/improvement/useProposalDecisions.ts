import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { toast } from '../../patterns/toast'
import type { ImprovementApi } from './api'
import { decideMany, refreshAfterDecision, type DecisionOutcome } from './decide'
import { decisionMessage, hasDetailedFailures } from './decisionResult'
import type { DecisionReport } from './DecisionResultDialog'
import type { RejectProgress } from './RejectDialog'
import type { DecisionBody, ProposalSummary } from './types'

export function useProposalDecisions(client: ImprovementApi) {
  const queryClient = useQueryClient()
  const [progress, setProgress] = useState<RejectProgress | null>(null)
  const [report, setReport] = useState<DecisionReport | null>(null)

  const run = async (
    proposals: readonly ProposalSummary[],
    body: DecisionBody,
  ): Promise<DecisionOutcome[]> => {
    const total = proposals.length
    setProgress({ done: 0, total })
    const outcomes = await decideMany(client.decide, proposals, body, (done) =>
      setProgress({ done, total }),
    )
    setProgress(null)
    await refreshAfterDecision(queryClient)
    void client.refreshRail()
    const message = decisionMessage(body.decision, outcomes)
    toast(message.text, message.tone)
    if (hasDetailedFailures(outcomes)) setReport({ verdict: body.decision, outcomes })
    return outcomes
  }

  return { run, progress, busy: progress !== null, report, closeReport: () => setReport(null) }
}
