import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction, Note, StateView } from '../../patterns'
import type { DetailHeader } from '../../patterns/DetailPage'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { isForbidden, isNothingToSettle, workflowError } from './errors'
import { InvocationFacts, SettleUnknown } from './RunDetail'
import type { WorkflowRunDetail, RunInvocation, WorkflowReconcileOutcome } from './types'

const OWNER = 'the workflow owner'

function failedMessage(error: unknown): string {
  if (isNothingToSettle(error)) return 'Nothing here needs your answer any more.'
  if (isForbidden(error)) return 'You cannot settle anything in this run.'
  return workflowError(error)
}

export function useSettleRun(api: ApiClient, runId: string) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const [pick, setPick] = useState<{
    invocation: RunInvocation
    outcome: WorkflowReconcileOutcome
  } | null>(null)
  const [problem, setProblem] = useState<string | undefined>()
  const query = useQuery({
    queryKey: ['workflow-settle', runId],
    queryFn: () => client.run(runId),
    retry: false,
  })
  const settle = useMutation({
    mutationFn: (chosen: { invocation: RunInvocation; outcome: WorkflowReconcileOutcome }) =>
      client.reconcileInvocation(chosen.invocation.run_id, chosen.invocation.id, chosen.outcome),
    onSuccess: async (result) => {
      setPick(null)
      setProblem(undefined)
      toast.success(
        result.already_decided ? 'That was already settled' : 'Saved. The run carries on',
      )
      await queryClient.invalidateQueries({ queryKey: ['workflow-settle', runId] })
    },
    onError: (error: unknown) => setProblem(workflowError(error)),
  })

  const dialog = (
    <ConfirmAction
      open={pick !== null}
      title={pick?.outcome === 'accepted' ? 'Confirm it was sent?' : 'Mark as not sent?'}
      body={
        pick?.outcome === 'accepted'
          ? "The run carries on as if the send had worked. Nothing is sent again. This can't be changed afterwards."
          : "The step fails and this run never sends it again. If it actually went out, a later run may send it again. This can't be changed afterwards."
      }
      tone={pick?.outcome === 'not_sent' ? 'danger' : 'primary'}
      confirmLabel={pick?.outcome === 'accepted' ? 'Yes, it was sent' : 'Yes, mark as not sent'}
      busyLabel="Saving…"
      busy={settle.isPending}
      error={problem}
      onCancel={() => {
        setPick(null)
        setProblem(undefined)
      }}
      onConfirm={() => pick && settle.mutate(pick)}
    />
  )

  const header = (): DetailHeader => ({
    eyebrow: 'Workflow',
    title: 'An action is waiting for your answer',
  })
  const notes = (detail: WorkflowRunDetail) =>
    detail.reduced ? undefined : (
      <Note
        tone="neutral"
        heading="You can open the whole run"
        action={{
          label: 'Open the run',
          href: `/workflows/${detail.run.artifact_id}?tab=runs&run=${detail.run.id}`,
        }}
      >
        You are an Editor of this workflow, so settle this action from the run page.
      </Note>
    )
  const sections = (detail: WorkflowRunDetail) =>
    detail.reduced
      ? [
          {
            id: 'workflow-run-waiting',
            title: 'Waiting for your answer',
            description: 'Nothing else of the run is shown to you.',
            body:
              (detail.invocations as unknown as RunInvocation[]).length === 0 ? (
                <StateView
                  state="empty"
                  message="Nothing is waiting for you. The run carries on."
                />
              ) : (
                <div className="tw:flex tw:flex-col tw:gap-4">
                  {(detail.invocations as unknown as RunInvocation[]).map((invocation) => (
                    <div key={invocation.id} className="tw:flex tw:flex-col tw:gap-3">
                      <SettleUnknown
                        invocation={invocation}
                        owner={OWNER}
                        onSettle={(outcome) => {
                          setProblem(undefined)
                          setPick({ invocation, outcome })
                        }}
                      />
                      <InvocationFacts invocation={invocation} />
                    </div>
                  ))}
                </div>
              ),
          },
        ]
      : []
  const failed = <StateView state="blocked" message={failedMessage(query.error)} />
  return { query, dialog, header, notes, sections, failed }
}
