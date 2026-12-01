import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  ConfirmAction,
  CopyValue,
  FactList,
  LoadFailed,
  ResultDialog,
  StateView,
  StatusMark,
  Timestamp,
  type Fact,
} from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { workflowError } from './errors'
import { EVENT_WEBHOOK_KEY } from './keys'
import type { EventWebhook, WorkflowShow } from './types'

const FAILURE_WORDS: Record<string, string> = {
  url_refused: 'The address was refused: it must be HTTPS and resolve to a public host.',
  secret_unreadable:
    "The signing secret can't be read; check the vault key. Events wait until it works.",
  request_failed: 'The address could not be reached.',
}

function failureWords(error: string | null | undefined): string {
  if (!error) return 'None'
  if (error.startsWith('http_')) return `The address answered ${error.slice(5)}.`
  return FAILURE_WORDS[error] ?? 'The delivery failed.'
}

export function EventWebhookSection({ api, show }: { api: ApiClient; show: WorkflowShow }) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const id = show.artifact_id
  const hook = useQuery({
    queryKey: EVENT_WEBHOOK_KEY(id),
    queryFn: () => client.eventWebhook(id),
    retry: false,
  })
  const [editing, setEditing] = useState(false)
  const [url, setUrl] = useState('')
  const [rotating, setRotating] = useState(false)
  const [removing, setRemoving] = useState(false)
  const [secret, setSecret] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | undefined>()

  const refresh = () => queryClient.invalidateQueries({ queryKey: EVENT_WEBHOOK_KEY(id) })
  const closeEditor = () => {
    setEditing(false)
    setUrl('')
    setProblem(undefined)
  }
  const openDialog = (open: (value: boolean) => void) => {
    setProblem(undefined)
    open(true)
  }
  const fail = (error: unknown) => setProblem(workflowError(error))

  const save = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: () => client.setEventWebhook(id, url.trim()),
    onSuccess: (result) => {
      closeEditor()
      setSecret(result.secret)
      return refresh()
    },
    onError: fail,
  })
  const rotate = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: () => client.rotateEventWebhookSecret(id),
    onSuccess: (result) => {
      setRotating(false)
      setProblem(undefined)
      setSecret(result.secret)
      return refresh()
    },
    onError: fail,
  })
  const remove = useMutation({
    mutationFn: () => client.removeEventWebhook(id),
    onSuccess: () => {
      setRemoving(false)
      setProblem(undefined)
      toast.success('Event address removed')
      return refresh()
    },
    onError: fail,
  })
  const reenable = useMutation({
    mutationFn: () => client.reenableEventWebhook(id),
    onSuccess: () => {
      toast.success('Deliveries are on again')
      return refresh()
    },
    onError: (error: unknown) => toast.error(workflowError(error)),
  })

  const data: EventWebhook | undefined = hook.data
  const configured = data?.configured === true
  const stopped = configured && data?.enabled === false

  const facts: Fact[] = data
    ? [
        { label: 'Address', value: data.url },
        {
          label: 'Deliveries',
          value: stopped ? <StatusMark tone="stopped" label="Stopped after failures" /> : 'On',
        },
        {
          label: 'Last delivery',
          value: <Timestamp value={data.last_success_at} empty="None yet" />,
        },
        {
          label: 'Waiting to send',
          value: String(data.queued),
        },
        {
          label: 'Given up on',
          value: String(data.dead),
          tone: data.dead > 0 ? 'danger' : undefined,
        },
        {
          label: 'Last problem',
          value: failureWords(data.last_error),
          tone: stopped ? 'danger' : undefined,
        },
      ]
    : []

  return (
    <SectionCard
      id="workflow-event-webhook"
      title="Run events"
      description="Send a signed message to your own address when a run starts, waits for a person or finishes. The message carries ids, states and counts, never the text of your workflow."
      actions={
        <>
          {stopped && (
            <Button
              type="button"
              variant="primary"
              size="small"
              disabled={reenable.isPending}
              onClick={() => reenable.mutate()}
            >
              Turn deliveries on
            </Button>
          )}
          {configured && (
            <>
              <Button
                type="button"
                variant="secondary"
                size="small"
                onClick={() => openDialog(setRotating)}
              >
                New secret…
              </Button>
              <Button
                type="button"
                variant="secondary"
                size="small"
                onClick={() => openDialog(setRemoving)}
              >
                Remove…
              </Button>
            </>
          )}
          <Button
            type="button"
            variant="secondary"
            size="small"
            onClick={() => openDialog(setEditing)}
          >
            {configured ? 'Change address…' : 'Set address…'}
          </Button>
        </>
      }
    >
      {hook.isPending ? (
        <StateView state="loading" size="inline" message="Loading the run events…" />
      ) : hook.isError ? (
        <LoadFailed what="the run events" query={hook} reason={workflowError(hook.error)} />
      ) : configured ? (
        <FactList facts={facts} layout="properties" label="Run events" />
      ) : (
        <StateView
          state="empty"
          size="inline"
          message="No address is set. Runs of this workflow send no events."
        />
      )}
      <ConfirmAction
        open={editing}
        title={configured ? 'Change the address' : 'Set the address'}
        body="Use a public HTTPS address. You get a new signing secret, shown once. Events still waiting for the old address are dropped."
        confirmLabel="Save address"
        busyLabel="Saving…"
        busy={save.isPending}
        confirmDisabled={url.trim() === ''}
        tone="primary"
        error={problem}
        initialFocusId="workflow-event-webhook-url"
        onCancel={closeEditor}
        onConfirm={() => save.mutate()}
      >
        <FormGroup>
          <Label htmlFor="workflow-event-webhook-url">Address</Label>
          <TextInput
            id="workflow-event-webhook-url"
            type="url"
            autoComplete="off"
            maxLength={2000}
            placeholder="https://example.com/agnes-events"
            value={url}
            onValueChange={setUrl}
          />
        </FormGroup>
      </ConfirmAction>
      <ConfirmAction
        open={rotating}
        title="Make a new secret?"
        body="The old secret stops working at once. Update your receiver with the new one."
        confirmLabel="Make new secret"
        busyLabel="Working…"
        busy={rotate.isPending}
        tone="danger"
        error={problem}
        onCancel={() => {
          setRotating(false)
          setProblem(undefined)
        }}
        onConfirm={() => rotate.mutate()}
      />
      <ConfirmAction
        open={removing}
        title="Remove the address?"
        body="Runs stop sending events. Events still waiting are dropped."
        confirmLabel="Remove address"
        busyLabel="Removing…"
        busy={remove.isPending}
        tone="danger"
        error={problem}
        onCancel={() => {
          setRemoving(false)
          setProblem(undefined)
        }}
        onConfirm={() => remove.mutate()}
      />
      {secret !== null && (
        <ResultDialog title="Your signing secret" onClose={() => setSecret(null)}>
          <p className="tw:m-0 tw:text-sm">
            Copy it now. It is shown only once. Your receiver checks each message with it.
          </p>
          <CopyValue label="Signing secret" value={secret} secret />
        </ResultDialog>
      )}
    </SectionCard>
  )
}
