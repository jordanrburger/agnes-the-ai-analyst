import { Button, Label, Textarea } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useId, useState } from 'react'
import { ChoiceList, FactList, Note, StateView, type ChoiceListItem } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { seedNewChatDraft } from '../chat/useComposerDraft'
import type { WorkflowsApi } from './api'
import { INSTANCE } from './instanceJob'
import { TEMPLATE_KEY, TEMPLATES_KEY } from './keys'
import { DESCRIBE, missingText, startMessage, templateFacts, WRITE } from './templateGallery'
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

export function NewWorkflowDialog({
  open,
  client,
  email,
  canInstance,
  onClose,
  onWrite,
  onInstance,
}: {
  open: boolean
  client: WorkflowsApi
  email: string
  canInstance: boolean
  onClose: () => void
  onWrite: (goal: string) => void
  onInstance: (goal: string) => void
}) {
  const notesId = useId()
  const hintId = useId()
  const navigate = useNavigate()
  const [choice, setChoice] = useState<string>(DESCRIBE)
  const [notes, setNotes] = useState('')
  const [failed, setFailed] = useState<string | undefined>(undefined)
  const templates = useQuery({
    queryKey: TEMPLATES_KEY,
    queryFn: client.templates,
    enabled: open,
    staleTime: Infinity,
  })
  const rows = templates.data?.templates ?? []
  const writing = choice === WRITE
  const instance = choice === INSTANCE
  const chosen = rows.find((t) => t.id === choice) ?? null
  const message = startMessage(chosen, notes)
  const items: ChoiceListItem<string>[] = [
    {
      value: DESCRIBE,
      title: 'Describe it yourself',
      description: 'Tell the designer about your process in your own words.',
      group: 'Start from scratch',
    },
    {
      value: WRITE,
      title: 'Write it yourself',
      description:
        'Write or paste the definition in YAML, in an editor that checks it as you type.',
      group: 'Start from scratch',
    },
    ...(canInstance
      ? [
          {
            value: INSTANCE,
            title: 'Run a service app job',
            description:
              'An instance workflow: it runs as Agnes and starts one job of an app bound to a service account, on a schedule or when an admin starts it.',
            group: 'For admins',
          },
        ]
      : []),
    ...rows.map((t) => ({
      value: t.id,
      title: t.title,
      description: t.summary,
      group: t.department,
      searchText: `${t.title} ${t.department} ${t.summary}`,
      detail: <TemplateDetail client={client} template={t} />,
    })),
  ]
  const close = () => {
    setChoice(DESCRIBE)
    setNotes('')
    setFailed(undefined)
    onClose()
  }
  const write = () => {
    const goal = notes
    setChoice(DESCRIBE)
    setNotes('')
    setFailed(undefined)
    onWrite(goal)
  }
  const setUp = () => {
    const goal = notes
    setChoice(DESCRIBE)
    setNotes('')
    setFailed(undefined)
    onInstance(goal)
  }
  const start = () => {
    if (!message) return
    if (!seedNewChatDraft(email, message)) {
      setFailed(
        'Your browser blocked handing the message to the chat. Allow site storage and try again.',
      )
      return
    }
    setNotes('')
    void navigate({ to: '/chat' })
  }
  return (
    <DialogShell
      open={open}
      size="large"
      title="New workflow"
      onDismiss={close}
      dirty={notes.trim() !== ''}
      initialFocusId={notesId}
      error={failed}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={close}>
            Cancel
          </Button>
          {instance ? (
            <Button type="button" onClick={setUp}>
              Set it up
            </Button>
          ) : writing ? (
            <Button type="button" onClick={write}>
              Open the editor
            </Button>
          ) : (
            <Button
              type="button"
              onClick={start}
              disabledReason={message ? undefined : 'Describe the process, or pick a template.'}
            >
              Start in chat
            </Button>
          )}
        </>
      }
    >
      <Label htmlFor={notesId}>What should it do?</Label>
      <Textarea
        id={notesId}
        aria-describedby={hintId}
        minRows={2}
        maxRows={5}
        maxLength={2000}
        value={notes}
        placeholder="“Every Monday, tell finance which cloud services cost more than last week”"
        onValueChange={setNotes}
      />
      <p id={hintId}>
        {instance
          ? 'It becomes the goal of the instance workflow. Nothing runs until an admin activates it.'
          : writing
            ? 'It becomes the goal line of the definition you write. Nothing runs until you activate it.'
            : 'The designer turns it into a workflow in a new chat: it asks what it still needs, checks the definition and saves a version for you to review. Nothing runs until you activate it.'}
      </p>
      {templates.isPending ? (
        <StateView state="loading" message="Loading templates…" />
      ) : templates.isError ? (
        <StateView
          state="failed"
          message="Could not load the templates. You can still describe the process yourself."
          action={
            <Button type="button" variant="secondary" onClick={() => void templates.refetch()}>
              Try again
            </Button>
          }
        />
      ) : null}
      <ChoiceList label="Start from" items={items} value={choice} onChange={setChoice} />
    </DialogShell>
  )
}
