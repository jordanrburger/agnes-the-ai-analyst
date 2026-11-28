import { Button, FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { placeErrors } from '../../api/errorMessages'
import {
  ConfirmAction,
  CopyValue,
  FactList,
  LoadFailed,
  Note,
  ResultDialog,
  StateView,
  Timestamp,
  type Fact,
} from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { workflowError } from './errors'
import { WEBHOOK_TRIGGER_KEY } from './keys'
import { pendingText, startState } from './startState'
import type { WebhookProvider, WebhookTrigger, WorkflowShow } from './types'
import { pluralize } from '../../patterns/pluralize'

const PROVIDERS: { value: WebhookProvider; label: string }[] = [
  { value: 'agnes', label: 'Standard signature (a secret is made for you)' },
  { value: 'github', label: 'GitHub webhook (your GitHub secret)' },
  { value: 'linear', label: 'Linear webhook (your Linear secret)' },
]

const SECRET_CODES = ['invalid_secret']

const ARM_FIELDS = {
  provider: ['secret_not_allowed'],
  secret: SECRET_CODES,
  rate_limit_per_hour: [],
  max_concurrent_runs: [],
}

const DEFAULT_RATE_LIMIT_PER_HOUR = 60
const DEFAULT_MAX_OPEN_RUNS = 3
const MAX_RATE_LIMIT_PER_HOUR = 10000
const MAX_OPEN_RUNS = 50

function whole(text: string, max: number): number | null {
  if (!/^\d+$/.test(text.trim())) return null
  const value = Number(text.trim())
  return value >= 1 && value <= max ? value : null
}

const plural = (count: number | null | undefined, one: string, many: string) =>
  pluralize(count ?? 0, one, many)

const PROVIDER_WORDS: Record<string, string> = {
  agnes: 'Standard signature',
  github: 'GitHub',
  linear: 'Linear',
  jira: 'Jira',
}

function jiraSteps(project: string | undefined): Fact[] {
  return [
    { label: 'Step 1', value: 'In Jira open System, then WebHooks, then Create a WebHook.' },
    {
      label: 'Step 2',
      value: 'Paste the address as the URL and the signing secret as the Secret.',
    },
    { label: 'Step 3', value: 'Choose the event Issue created.' },
    { label: 'Step 4', value: `In the filter box enter project = ${project ?? 'KEY'}` },
  ]
}

export function WebhookTriggerSection({ api, show }: { api: ApiClient; show: WorkflowShow }) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const id = show.artifact_id
  const trigger = useQuery({
    queryKey: WEBHOOK_TRIGGER_KEY(id),
    queryFn: () => client.webhookTrigger(id),
    retry: false,
  })
  const [arming, setArming] = useState(false)
  const [rotating, setRotating] = useState(false)
  const [disarming, setDisarming] = useState(false)
  const [provider, setProvider] = useState<WebhookProvider>('agnes')
  const [senderSecret, setSenderSecret] = useState('')
  const [rateLimit, setRateLimit] = useState('')
  const [maxOpen, setMaxOpen] = useState('')
  const [secret, setSecret] = useState<string | null>(null)
  const [fireUrl, setFireUrl] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | undefined>()

  const data: WebhookTrigger | undefined = trigger.data
  const armed = data?.armed === true
  const rateValue = whole(rateLimit, MAX_RATE_LIMIT_PER_HOUR)
  const openValue = whole(maxOpen, MAX_OPEN_RUNS)
  const { armJira, jira, shownEvent, pending, rearmNote } = startState(data)
  const ownSecret = !jira && (armed ? data?.provider : provider) !== 'agnes'

  const refresh = () => queryClient.invalidateQueries({ queryKey: WEBHOOK_TRIGGER_KEY(id) })
  const reset = () => {
    setSenderSecret('')
    setProvider('agnes')
    setProblem(undefined)
    if (!arm.isPending) arm.reset()
    if (!rotate.isPending) rotate.reset()
  }
  const fail = (error: unknown) => {
    setSenderSecret('')
    setProblem(workflowError(error))
  }
  const failInPlace = () => setSenderSecret('')
  const shown = (result: { secret?: string | null; fire_url?: string | null }, done: string) => {
    setFireUrl(result.fire_url ?? null)
    if (result.secret) setSecret(result.secret)
    else toast.success(done)
  }

  const arm = useMutation({
    meta: { success: { inPlace: true } },
    gcTime: 0,
    mutationFn: () =>
      client.armWebhookTrigger(id, {
        provider: armJira ? 'jira' : provider,
        secret: armJira || provider === 'agnes' ? null : senderSecret.trim(),
        rate_limit_per_hour: rateValue ?? DEFAULT_RATE_LIMIT_PER_HOUR,
        max_concurrent_runs: openValue ?? DEFAULT_MAX_OPEN_RUNS,
      }),
    onSuccess: (result) => {
      setArming(false)
      reset()
      shown(result, 'Turned on')
      arm.reset()
      return refresh()
    },
    onError: failInPlace,
  })
  const rotate = useMutation({
    meta: { success: { inPlace: true } },
    gcTime: 0,
    mutationFn: () => client.rotateWebhookTriggerSecret(id, ownSecret ? senderSecret.trim() : null),
    onSuccess: (result) => {
      setRotating(false)
      reset()
      shown(result, 'Secret replaced')
      rotate.reset()
      return refresh()
    },
    onError: failInPlace,
  })
  const armProblems = placeErrors(arm.error, ARM_FIELDS)
  const rotated = placeErrors(rotate.error, { secret: SECRET_CODES })
  const secretError = arming ? armProblems.at('secret') : rotated.at('secret')
  const disarm = useMutation({
    mutationFn: () => client.disarmWebhookTrigger(id),
    onSuccess: () => {
      setDisarming(false)
      reset()
      toast.success('Turned off')
      return refresh()
    },
    onError: fail,
  })

  if (!trigger.isPending && !trigger.isError && !armed && data?.declared !== true) return null

  const facts: Fact[] =
    data && armed
      ? [
          { label: 'Address', value: data.fire_url ?? '' },
          ...(jira && data.declared_event
            ? [
                {
                  label: 'Jira project',
                  value: `${data.declared_event.project} on ${data.declared_event.site}`,
                },
              ]
            : []),
          { label: 'Signed by', value: PROVIDER_WORDS[data.provider ?? ''] ?? data.provider ?? '' },
          {
            label: 'Limits',
            value: `${plural(data.rate_limit_per_hour, 'call', 'calls')} an hour, ${plural(data.max_concurrent_runs, 'open run', 'open runs')}`,
          },
          { label: 'Turned on', value: <Timestamp value={data.armed_at} empty="Unknown" /> },
          {
            label: 'Last call',
            value: <Timestamp value={data.last_delivery_at} empty="None yet" />,
          },
          {
            label: 'Last 24 hours',
            value: `Started ${data.accepted_24h} · Ignored ${data.ignored_24h} · Over the hourly limit ${data.rate_limited_24h} · Too many open runs or an old address ${data.rejected_24h}. Calls with a wrong signature or an old timestamp are refused and not counted; the audit log keeps them.`,
          },
        ]
      : []

  const secretField = (
    <FormGroup state={secretError ? 'error' : 'default'}>
      <Label htmlFor="workflow-webhook-trigger-secret">Your sender's signing secret</Label>
      <TextInput
        id="workflow-webhook-trigger-secret"
        type="password"
        autoComplete="off"
        value={senderSecret}
        onValueChange={setSenderSecret}
      />
      {secretError && <FormGroup.Error role="alert">{secretError}</FormGroup.Error>}
    </FormGroup>
  )

  return (
    <SectionCard
      id="workflow-webhook-trigger"
      title={jira ? 'Event start: a new Jira issue' : 'Start from another system'}
      description={
        jira
          ? "A new issue in the Jira project starts a live run with your rights. The issue (key, summary, description, reporter) becomes the run's input, handed to agents as content, never as instructions. Issues created while the workflow is paused are dropped."
          : "A signed HTTP call starts a live run with your rights. The call's body becomes the run's input, handed to agents as content, never as instructions."
      }
      actions={
        armed ? (
          <>
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => {
                reset()
                setRotating(true)
              }}
            >
              New secret…
            </Button>
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => {
                reset()
                setDisarming(true)
              }}
            >
              Turn off…
            </Button>
          </>
        ) : data?.declared ? (
          <Button
            type="button"
            variant="secondary"
            size="small"
            onClick={() => {
              reset()
              setRateLimit(String(data?.rate_limit_per_hour ?? DEFAULT_RATE_LIMIT_PER_HOUR))
              setMaxOpen(String(data?.max_concurrent_runs ?? DEFAULT_MAX_OPEN_RUNS))
              setArming(true)
            }}
          >
            Turn on…
          </Button>
        ) : undefined
      }
    >
      {pending && <Note tone="neutral">{pendingText(pending)}</Note>}
      {rearmNote && (
        <Note tone="warn">
          This workflow now starts differently from how it was turned on. Turn it off and on again
          to use the new start.
        </Note>
      )}
      {trigger.isPending ? (
        <StateView state="loading" size="inline" message="Loading the start settings…" />
      ) : trigger.isError ? (
        <LoadFailed
          what="the start settings"
          query={trigger}
          reason={workflowError(trigger.error)}
        />
      ) : armed ? (
        <>
          <FactList facts={facts} layout="properties" label="Start from another system" />
          {jira && (
            <FactList
              facts={jiraSteps(shownEvent?.project)}
              layout="properties"
              label="Set up Jira"
            />
          )}
        </>
      ) : (
        <StateView
          state="empty"
          size="inline"
          message={
            jira
              ? 'This workflow starts on new Jira issues, but it is off. Turn it on to get its address and secret.'
              : 'This workflow can be started from another system, but it is off. Turn it on to get its address and secret.'
          }
        />
      )}
      <ConfirmAction
        open={arming}
        title={jira ? 'Turn on starting from Jira?' : 'Turn on starting from another system?'}
        body={
          jira
            ? 'You get the address for Jira to call and a signing secret shown once.'
            : 'You get the address to call and, for a standard signature, a signing secret shown once.'
        }
        confirmLabel="Turn on"
        busyLabel="Turning on…"
        busy={arm.isPending}
        confirmDisabled={
          (!jira && provider !== 'agnes' && senderSecret.trim() === '') ||
          rateValue === null ||
          openValue === null
        }
        tone="primary"
        error={armProblems.rest}
        initialFocusId="workflow-webhook-trigger-provider"
        onCancel={() => {
          setArming(false)
          reset()
        }}
        onConfirm={() => arm.mutate()}
      >
        {!jira && (
          <FormGroup state={armProblems.at('provider') ? 'error' : 'default'}>
            <Label htmlFor="workflow-webhook-trigger-provider">Who signs the calls</Label>
            <Select
              id="workflow-webhook-trigger-provider"
              items={PROVIDERS}
              value={provider}
              onValueChange={(value) => setProvider(value as WebhookProvider)}
            />
            {armProblems.at('provider') && (
              <FormGroup.Error role="alert">{armProblems.at('provider')}</FormGroup.Error>
            )}
          </FormGroup>
        )}
        {!jira && provider !== 'agnes' && secretField}
        <FormGroup state={armProblems.at('rate_limit_per_hour') ? 'error' : 'default'}>
          <Label htmlFor="workflow-webhook-trigger-rate">Most calls an hour (1 to 10,000)</Label>
          <TextInput
            id="workflow-webhook-trigger-rate"
            inputMode="numeric"
            autoComplete="off"
            value={rateLimit}
            onValueChange={setRateLimit}
          />
          {armProblems.at('rate_limit_per_hour') && (
            <FormGroup.Error role="alert">{armProblems.at('rate_limit_per_hour')}</FormGroup.Error>
          )}
        </FormGroup>
        <FormGroup state={armProblems.at('max_concurrent_runs') ? 'error' : 'default'}>
          <Label htmlFor="workflow-webhook-trigger-open">Most open runs at once (1 to 50)</Label>
          <TextInput
            id="workflow-webhook-trigger-open"
            inputMode="numeric"
            autoComplete="off"
            value={maxOpen}
            onValueChange={setMaxOpen}
          />
          {armProblems.at('max_concurrent_runs') && (
            <FormGroup.Error role="alert">{armProblems.at('max_concurrent_runs')}</FormGroup.Error>
          )}
        </FormGroup>
      </ConfirmAction>
      <ConfirmAction
        open={rotating}
        title="Replace the secret?"
        body={
          ownSecret
            ? 'Enter the new secret your sender uses. The old one stops working at once.'
            : 'The old secret stops working at once. Update the sender with the new one.'
        }
        confirmLabel="Replace secret"
        busyLabel="Working…"
        busy={rotate.isPending}
        confirmDisabled={ownSecret && senderSecret.trim() === ''}
        tone="danger"
        error={rotated.rest}
        onCancel={() => {
          setRotating(false)
          reset()
        }}
        onConfirm={() => rotate.mutate()}
      >
        {ownSecret && secretField}
      </ConfirmAction>
      <ConfirmAction
        open={disarming}
        title={jira ? 'Turn off starting from Jira?' : 'Turn off starting from another system?'}
        body="Calls are refused from now on. Runs already started continue. Turning it on again makes a new secret."
        confirmLabel="Turn off"
        busyLabel="Turning off…"
        busy={disarm.isPending}
        tone="danger"
        error={problem}
        onCancel={() => {
          setDisarming(false)
          reset()
        }}
        onConfirm={() => disarm.mutate()}
      />
      {secret !== null && (
        <ResultDialog
          title="Your signing secret"
          onClose={() => {
            setSecret(null)
            setFireUrl(null)
          }}
        >
          <p className="tw:m-0 tw:text-sm">
            {jira
              ? 'Copy it now. It is shown only once. Paste it into Jira as the Secret.'
              : 'Copy it now. It is shown only once. Sign each call with it as the user guide shows.'}
          </p>
          {fireUrl && <CopyValue label="Address" value={fireUrl} />}
          <CopyValue label="Signing secret" value={secret} secret />
          {jira && (
            <FactList
              facts={jiraSteps(shownEvent?.project)}
              layout="properties"
              label="Set up Jira"
            />
          )}
        </ResultDialog>
      )}
    </SectionCard>
  )
}
