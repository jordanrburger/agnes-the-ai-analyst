import { Button, ButtonInline, FormGroup, Label, Textarea } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useId, useState } from 'react'
import {
  ChoiceList,
  FactList,
  Note,
  pluralize,
  StateView,
  TagChip,
  type ChoiceListItem,
} from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import type { WorkflowsApi } from './api'
import { handFirstAsk } from './designer'
import { workflowError } from './errors'
import { LIST_KEY, TEMPLATE_KEY, TEMPLATES_KEY } from './keys'
import { missingText, newDraft, templateFacts, type NewDraft } from './templateGallery'
import type { WorkflowTemplate } from './types'

function TemplateDetail({
  client,
  template,
}: {
  client: WorkflowsApi
  template: WorkflowTemplate
}) {
  const detail = useQuery({
    queryKey: TEMPLATE_KEY(template.id),
    queryFn: () => client.template(template.id),
    staleTime: Infinity,
  })
  const missing = missingText(template)
  return (
    <>
      {missing ? (
        <Note tone="warn" role="status">
          {missing}
        </Note>
      ) : null}
      {detail.data ? (
        <FactList facts={templateFacts(detail.data)} label={`About ${template.title}`} />
      ) : detail.isError ? (
        <StateView
          state="failed"
          message="Could not load this template."
          action={
            <Button type="button" variant="secondary" onClick={() => void detail.refetch()}>
              Try again
            </Button>
          }
        />
      ) : (
        <StateView state="loading" message="Loading the template…" />
      )}
    </>
  )
}

const CHIPS = 3

function exampleChips(rows: readonly WorkflowTemplate[], chosen: WorkflowTemplate | null) {
  const picked = [...rows.filter((t) => t.available), ...rows.filter((t) => !t.available)].slice(
    0,
    CHIPS,
  )
  return chosen && !picked.some((t) => t.id === chosen.id) ? [...picked, chosen] : picked
}

export function NewWorkflowDialog({
  open,
  client,
  onClose,
}: {
  open: boolean
  client: WorkflowsApi
  onClose: () => void
}) {
  const notesId = useId()
  const hintId = useId()
  const examplesId = useId()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [chosenId, setChosenId] = useState<string | null>(null)
  const [browsing, setBrowsing] = useState(false)
  const [pending, setPending] = useState('')
  const [notes, setNotes] = useState('')
  const [failed, setFailed] = useState<string | undefined>(undefined)
  const templates = useQuery({
    queryKey: TEMPLATES_KEY,
    queryFn: client.templates,
    enabled: open,
    staleTime: Infinity,
  })
  const rows = templates.data?.templates ?? []
  const chosen = rows.find((t) => t.id === chosenId) ?? null
  const missing = chosen ? missingText(chosen) : null
  const draft = newDraft(chosen, notes)
  const items: ChoiceListItem<string>[] = rows.map((t) => ({
    value: t.id,
    title: t.title,
    description: t.summary,
    group: t.department,
    searchText: `${t.title} ${t.department} ${t.summary}`,
    detail: <TemplateDetail client={client} template={t} />,
  }))
  const reset = () => {
    setChosenId(null)
    setBrowsing(false)
    setPending('')
    setNotes('')
    setFailed(undefined)
  }
  const create = useMutation({
    mutationFn: (next: NewDraft) => client.create(next.yaml, next.title),
    meta: { errorShownInline: true, success: { inPlace: true } },
    onSuccess: (saved, next) => {
      void queryClient.invalidateQueries({ queryKey: LIST_KEY })
      handFirstAsk(saved.artifact_id, next.ask)
      reset()
      onClose()
      void navigate({
        to: '/workflows/$artifact_id',
        params: { artifact_id: saved.artifact_id },
      })
    },
    onError: (error) => setFailed(`Nothing was created: ${workflowError(error)}`),
  })
  const close = () => {
    reset()
    onClose()
  }
  const browse = () => {
    setPending(chosenId ?? rows[0]?.id ?? '')
    setBrowsing(true)
  }
  const useTemplate = () => {
    setChosenId(pending)
    setBrowsing(false)
  }
  const start = () => {
    if (!draft || create.isPending) return
    setFailed(undefined)
    create.mutate(draft)
  }
  return (
    <DialogShell
      open={open}
      size={browsing ? 'large' : 'small'}
      title="New workflow"
      onDismiss={close}
      dirty={notes.trim() !== ''}
      initialFocusId={notesId}
      error={failed}
      actions={
        browsing ? (
          <>
            <Button type="button" variant="invisible" onClick={() => setBrowsing(false)}>
              Back
            </Button>
            <Button
              type="button"
              onClick={useTemplate}
              disabledReason={pending ? undefined : 'Pick a template.'}
            >
              Use this template
            </Button>
          </>
        ) : (
          <>
            <Button type="button" variant="invisible" onClick={close}>
              Cancel
            </Button>
            <Button
              type="button"
              onClick={start}
              disabledReason={
                create.isPending
                  ? 'Creating the workflow…'
                  : draft
                    ? undefined
                    : 'Describe the process, or pick an example.'
              }
            >
              {create.isPending ? 'Starting…' : 'Start'}
            </Button>
          </>
        )
      }
    >
      {browsing ? (
        <ChoiceList label="Templates" items={items} value={pending} onChange={setPending} />
      ) : (
        <>
          <FormGroup>
            <Label htmlFor={notesId}>What should happen, and when?</Label>
            <Textarea
              id={notesId}
              aria-describedby={hintId}
              minRows={3}
              maxRows={6}
              maxLength={2000}
              value={notes}
              placeholder="Every Monday, tell finance which cloud services cost more than last week"
              onValueChange={setNotes}
            />
            <FormGroup.Help id={hintId}>
              Start opens an empty workflow in the diagram, and the designer builds the steps from
              this. Nothing runs until you turn it on.
            </FormGroup.Help>
          </FormGroup>
          {templates.isPending ? (
            <StateView state="loading" message="Loading examples…" />
          ) : templates.isError ? (
            <StateView
              state="failed"
              message="Could not load the examples. You can still describe the process."
              action={
                <Button type="button" variant="secondary" onClick={() => void templates.refetch()}>
                  Try again
                </Button>
              }
            />
          ) : rows.length > 0 ? (
            <FormGroup role="group" aria-labelledby={examplesId}>
              <FormGroup.Help id={examplesId}>Or start from an example</FormGroup.Help>
              <FormGroup.Help>
                {exampleChips(rows, chosen).map((t) => (
                  <TagChip
                    key={t.id}
                    pill
                    active={t.id === chosenId}
                    onSelect={() => setChosenId(t.id === chosenId ? null : t.id)}
                  >
                    {t.title}
                  </TagChip>
                ))}
                <ButtonInline type="button" variant="link" onClick={browse}>
                  {`All ${pluralize(rows.length, 'template')}`}
                </ButtonInline>
              </FormGroup.Help>
              {chosen ? <FormGroup.Help>{chosen.summary}</FormGroup.Help> : null}
              {missing ? (
                <Note tone="warn" role="status">
                  {missing}
                </Note>
              ) : null}
            </FormGroup>
          ) : null}
        </>
      )}
    </DialogShell>
  )
}
