import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction } from '../../patterns'
import type { PersonOption } from '../../patterns/PersonPicker'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { workflowError } from './errors'
import { ALL_OF, LIST_KEY } from './keys'
import type { WorkflowShow } from './types'
import { WorkflowPersonPicker } from './WorkflowPersonPicker'

export function HandoverSection({ api, show }: { api: ApiClient; show: WorkflowShow }) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [person, setPerson] = useState<PersonOption | null>(null)
  const [problem, setProblem] = useState<string | undefined>()
  const close = () => {
    setOpen(false)
    setPerson(null)
    setProblem(undefined)
  }
  const handover = useMutation({
    mutationFn: () => client.handover(show.artifact_id, person!.id),
    onSuccess: () => {
      close()
      toast.success('Handed over. The workflow is paused until the new owner resumes it.')
      return Promise.all([
        queryClient.invalidateQueries({ queryKey: ALL_OF(show.artifact_id) }),
        queryClient.invalidateQueries({ queryKey: LIST_KEY }),
      ])
    },
    onError: (error: unknown) => setProblem(workflowError(error)),
  })

  return (
    <SectionCard
      id="workflow-handover"
      title="Hand over"
      tone="danger"
      description="Give this workflow to another person."
      actions={
        <Button type="button" variant="danger" size="small" onClick={() => setOpen(true)}>
          Hand over…
        </Button>
      }
    >
      <p className="tw:m-0 tw:text-sm">
        The workflow is paused, approvals waiting are cancelled, consents that do not allow a
        successor end and deputies are removed. The new owner resumes it and activates it again.
      </p>
      <ConfirmAction
        open={open}
        title="Hand this workflow to someone else?"
        body="You stop being its owner. This cannot be undone from here."
        confirmLabel="Hand over"
        busyLabel="Handing over…"
        busy={handover.isPending}
        confirmDisabled={person === null}
        tone="danger"
        error={problem}
        initialFocusId="workflow-handover-person"
        onCancel={close}
        onConfirm={() => handover.mutate()}
      >
        <WorkflowPersonPicker
          api={api}
          id="workflow-handover-person"
          label="New owner"
          value={person}
          onChange={setPerson}
          taken={(candidate) => (candidate.id === show.owner_user_id ? 'The current owner' : null)}
        />
      </ConfirmAction>
    </SectionCard>
  )
}
