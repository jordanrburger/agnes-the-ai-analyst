import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApprovalConfirm } from './ApprovalDecision'
import { RUN_KEY } from './keys'
import type { StepTitles } from './present'
import { StepWaits, useViewerWaits, waitRef } from './StepWaits'
import type { RunStep } from './types'
import { useAnswerTask } from './useAnswerTask'
import { useApprovalDecision } from './useApprovalDecision'

export function StepWaitPanel({
  api,
  workflowId,
  runId,
  step,
  titles,
  final = false,
}: {
  api: ApiClient
  workflowId: string
  runId: string
  step: RunStep
  titles: StepTitles
  final?: boolean
}) {
  const viewerWait = useViewerWaits(api, workflowId, step.run_id, [step])
  const answers = useAnswerTask(api, [RUN_KEY(workflowId, runId)])
  const [decided, setDecided] = useState<ReadonlySet<string>>(() => new Set())
  const decision = useApprovalDecision(api, [RUN_KEY(workflowId, runId)], (choice) =>
    setDecided((current) => new Set(current).add(choice.approval.id)),
  )
  const wait = step.waits_for
  if (!wait) return null
  const waitId = waitRef(step)
  return (
    <>
      <StepWaits
        wait={wait}
        waitId={waitId}
        found={viewerWait(step)}
        sent={waitId !== null && (answers.problems[waitId] === '' || decided.has(waitId))}
        answering={waitId !== null && answers.busyTaskId === waitId}
        problem={(waitId && answers.problems[waitId]) || undefined}
        titles={titles}
        final={final}
        onAnswer={answers.answer}
        onDecide={decision.choose}
      />
      <ApprovalConfirm decision={decision} open />
    </>
  )
}
