import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useCallback, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { useFormSections, type FormValues } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'
import type { WorkflowsApi } from './api'
import { starterDefinition } from './definitionCheck'
import { workflowError } from './errors'
import { LIST_KEY } from './keys'
import { readinessHref } from './readiness'
import { useDefinitionDraft } from './useDefinitionDraft'

function WriteWorkflowForm({
  client,
  starter,
  onClose,
}: {
  client: WorkflowsApi
  starter: string
  onClose: () => void
}) {
  const forms = useFormSections()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [title, setTitle] = useState('')
  const [failed, setFailed] = useState<string | undefined>(undefined)
  const draft = useDefinitionDraft({
    client,
    initial: starter,
    instance: false,
    label: 'Definition (YAML)',
  })
  const { onValuesChange: draftChange } = draft
  const onValuesChange = useCallback(
    (values: FormValues) => {
      setTitle(typeof values.title === 'string' ? values.title : '')
      draftChange(values)
    },
    [draftChange],
  )
  const create = useMutation({
    mutationFn: ({ yaml, name }: { yaml: string; name: string }) =>
      client.create(yaml, name || null),
    meta: { errorShownInline: true },
    onSuccess: (saved, { name }) => {
      toast.success(
        `${name ? `“${name}”` : 'The workflow'} is saved as version 1. Nothing runs until you activate it.`,
      )
      void queryClient.invalidateQueries({ queryKey: LIST_KEY })
      onClose()
      void navigate({ href: readinessHref(saved.artifact_id, null) })
    },
    onError: (error, { yaml }) => {
      setFailed(
        draft.showSaveFailure(error, yaml)
          ? 'Nothing was saved. Fix the problems shown under the definition, then create it again.'
          : `Nothing was saved: ${workflowError(error)}`,
      )
    },
  })
  const blockedReason = create.isPending ? 'Creating the workflow…' : draft.blockedReason
  const dirty = forms.dirty

  return (
    <DialogShell
      open
      size="large"
      title="New workflow"
      onDismiss={onClose}
      dirty={dirty}
      error={failed}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            disabledReason={blockedReason ?? undefined}
            onClick={() => {
              setFailed(undefined)
              create.mutate({ yaml: draft.text, name: title.trim() })
            }}
          >
            {create.isPending ? 'Creating…' : 'Create workflow'}
          </Button>
        </>
      }
    >
      <p>
        Write or paste the workflow’s definition in YAML. It is checked as you type. Creating the
        workflow saves version 1; nothing runs until you activate it.
      </p>
      {forms.body(
        {
          id: 'workflow-write',
          title: 'New workflow',
          fields: [
            {
              kind: 'text',
              name: 'title',
              label: 'Title',
              maxLength: 500,
              placeholder: 'Weekly cloud cost check',
              help: 'Optional. Leave it empty to use the name on the definition’s workflow line.',
            },
            { ...draft.field, inputLocked: create.isPending },
          ],
          values: { title: '', yaml: starter },
          hideSubmit: true,
          onValuesChange,
          onSubmit: async () => {},
        },
        'workflow-write',
      )}
      {draft.warnings}
    </DialogShell>
  )
}

export function WriteWorkflowDialog({
  open,
  client,
  goal,
  onClose,
}: {
  open: boolean
  client: WorkflowsApi
  goal: string
  onClose: () => void
}) {
  if (!open) return null
  return <WriteWorkflowForm client={client} starter={starterDefinition(goal)} onClose={onClose} />
}
