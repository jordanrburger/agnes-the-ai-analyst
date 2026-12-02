import {
  Button,
  Checkbox,
  FormGroup,
  Label,
  PasswordInput,
  Select,
  Textarea,
  TextInput,
} from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import { ConfirmAction, CopyValue, Note, ResultTable, StateView, StatusMark } from '../../patterns'
import { BuilderItem, BuilderSection } from '../../patterns/BuilderShell'
import { formatTimestamp } from '../../patterns/timeFormat'
import { toast } from '../../patterns/toast'
import { ChipField } from './ChipField'
import {
  TRIGGER_LIMIT,
  blankTriggerForm,
  conditionText,
  deliveryTone,
  eventPlaceholder,
  loadFailure,
  loadFailureSummary,
  mutationError,
  sentence,
  suppliesSecret,
  triggerRequest,
  triggersSummary,
  type Delivery,
  type Trigger,
  type TriggerForm,
  type TriggerWithSecret,
  type Verifier,
} from '../agent-settings/autonomyModel'
import { WordSwitch } from './WordSwitch'
import { SectionLoadFailure, type SectionChrome } from './SectionLoadFailure'
import { autonomyKey, type Autonomy } from '../agent-settings/useAutonomy'

const VERIFIERS: { value: Verifier; label: string }[] = [
  { value: 'agnes', label: 'Agnes signature (any script)' },
  { value: 'github', label: 'GitHub webhook' },
  { value: 'linear', label: 'Linear webhook' },
]

interface Revealed {
  name: string
  secret: string
  fireUrl: string
}

type Pending = { kind: 'delete'; trigger: Trigger } | { kind: 'rotate'; trigger: Trigger }

function Deliveries({ autonomy, trigger }: { autonomy: Autonomy; trigger: Trigger }) {
  const deliveries = useQuery({
    queryKey: autonomyKey(autonomy.target?.id ?? '', `deliveries:${trigger.id}`),
    queryFn: () => autonomy.client.deliveries(autonomy.target?.slug ?? '', trigger.id),
    refetchOnMount: 'always',
    retry: false,
  })
  const rows: Delivery[] | undefined = deliveries.data
  if (deliveries.isPending) return <StateView state="loading" message="Loading deliveries…" />
  if (!rows)
    return (
      <Note tone="danger" role="alert">
        Could not load deliveries.
      </Note>
    )
  return (
    <ResultTable
      label={`Recent deliveries of ${trigger.name}`}
      columns={['Received', 'Status', 'Delivery', 'Run']}
      rows={rows.map((row) => [
        formatTimestamp(row.received_at),
        sentence(row.status),
        row.delivery_id.slice(0, 16),
        row.run_id ? row.run_id.slice(0, 8) : '—',
      ])}
      empty="Nothing has arrived yet (deliveries are kept 30 days)."
    />
  )
}

function TriggerRow({
  autonomy,
  trigger,
  onAsk,
}: {
  autonomy: Autonomy
  trigger: Trigger
  onAsk: (pending: Pending) => void
}) {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const id = autonomy.target?.id ?? ''
  const toggle = () => {
    setBusy(true)
    autonomy.client
      .setTriggerEnabled(autonomy.target?.slug ?? '', trigger.id, !trigger.enabled)
      .then((updated) =>
        queryClient.setQueryData<Trigger[]>(autonomyKey(id, 'triggers'), (rows) =>
          rows?.map((row) => (row.id === trigger.id ? updated : row)),
        ),
      )
      .catch((failure: unknown) =>
        toast.error(`Could not update the trigger: ${mutationError(failure, 'try again')}`),
      )
      .finally(() => setBusy(false))
  }
  const events = trigger.event_filter.length ? trigger.event_filter.join(' ') : 'every event'
  return (
    <BuilderItem
      title={
        <span className={trigger.enabled ? undefined : 'tw:text-muted-foreground'}>
          {trigger.name} · {trigger.verifier}
        </span>
      }
      actions={
        <span className="tw:flex tw:gap-2">
          <WordSwitch
            checked={trigger.enabled}
            disabled={busy}
            onChange={toggle}
            label={`${trigger.name} is ${trigger.enabled ? 'on' : 'off'}`}
            word={trigger.enabled ? 'On' : 'Off'}
          />
          <Button variant="danger" size="small" onClick={() => onAsk({ kind: 'delete', trigger })}>
            Delete
          </Button>
        </span>
      }
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Events: {events} · {trigger.rate_limit_per_hour}/hour
      </p>
      {trigger.payload_filter.length > 0 && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Only when: {trigger.payload_filter.map(conditionText).join(' · ')}
        </p>
      )}
      <p className="tw:m-0 tw:flex tw:items-center tw:gap-1.5 tw:text-sm tw:text-muted-foreground">
        {trigger.last_fired_at ? (
          <>
            Last fired {formatTimestamp(trigger.last_fired_at)}
            {trigger.last_status && (
              <>
                {' · '}
                <StatusMark
                  tone={deliveryTone(trigger.last_status)}
                  label={sentence(trigger.last_status)}
                />
              </>
            )}
          </>
        ) : (
          'Has not fired yet'
        )}
      </p>
      <CopyValue label="Fire URL" value={trigger.fire_url} copiedLabel="Copied" />
      <span className="tw:flex tw:flex-wrap tw:gap-2">
        <Button variant="secondary" size="small" onClick={() => onAsk({ kind: 'rotate', trigger })}>
          Rotate secret
        </Button>
        <Button
          variant="secondary"
          size="small"
          aria-expanded={open}
          onClick={() => setOpen((was) => !was)}
        >
          {open ? 'Hide deliveries' : 'Recent deliveries'}
        </Button>
      </span>
      {open && <Deliveries autonomy={autonomy} trigger={trigger} />}
    </BuilderItem>
  )
}

function RevealBox({ revealed, onDone }: { revealed: Revealed; onDone: () => void }) {
  return (
    <Note tone="warn" role="status" heading={`Signing secret for ${revealed.name} — shown once`}>
      <p className="tw:m-0">
        Store it in the sender now. Agnes keeps it encrypted and will not show it again; rotate the
        secret if it is lost.
      </p>
      <CopyValue label="Signing secret" value={revealed.secret} />
      <CopyValue label="Fire URL" value={revealed.fireUrl} />
      <span>
        <Button variant="primary" size="small" onClick={onDone}>
          I have stored it
        </Button>
      </span>
    </Note>
  )
}

function TriggerFormFields({
  form,
  onChange,
}: {
  form: TriggerForm
  onChange: (next: TriggerForm) => void
}) {
  const ids = {
    name: useId(),
    verifier: useId(),
    secret: useId(),
    prompt: useId(),
    when: useId(),
    rate: useId(),
    enabled: useId(),
  }
  const set = <K extends keyof TriggerForm>(key: K, value: TriggerForm[K]) =>
    onChange({ ...form, [key]: value })
  return (
    <>
      <FormGroup>
        <Label htmlFor={ids.name}>Name — unique per agent</Label>
        <TextInput
          id={ids.name}
          value={form.name}
          maxLength={64}
          placeholder="e.g. pr-review"
          autoComplete="off"
          onValueChange={(value) => set('name', value)}
        />
      </FormGroup>
      <FormGroup>
        <Label id={ids.verifier}>Verifier — how a delivery proves it came from the sender</Label>
        <Select
          aria-labelledby={ids.verifier}
          items={VERIFIERS}
          value={form.verifier}
          onValueChange={(value) => {
            const verifier = VERIFIERS.find((option) => option.value === value)?.value
            if (verifier)
              onChange({ ...form, verifier, secret: verifier === 'agnes' ? '' : form.secret })
          }}
        />
      </FormGroup>
      {suppliesSecret(form.verifier) && (
        <FormGroup>
          <Label htmlFor={ids.secret}>
            Signing secret — optional; the one you typed into{' '}
            {form.verifier === 'github' ? 'GitHub' : 'Linear'}
          </Label>
          <PasswordInput
            id={ids.secret}
            value={form.secret}
            autoComplete="new-password"
            placeholder="Leave empty and Agnes generates one to paste there"
            onValueChange={(value) => set('secret', value)}
          />
        </FormGroup>
      )}
      <FormGroup>
        <Label htmlFor={ids.prompt}>
          Prompt template — what the agent is asked on every delivery
        </Label>
        <Textarea
          id={ids.prompt}
          value={form.prompt}
          minRows={4}
          placeholder="e.g. Review pull request {{ payload.pull_request.html_url }} and comment with findings."
          onValueChange={(value) => set('prompt', value)}
        />
        <FormGroup.Help>
          Jinja2, sandboxed. Variables: <code>{'{{ payload... }}'}</code> (the JSON body),{' '}
          <code>{'{{ event }}'}</code>, <code>{'{{ delivery_id }}'}</code>,{' '}
          <code>{'{{ trigger }}'}</code>. Every value is fenced as untrusted content before the
          agent sees it.
        </FormGroup.Help>
      </FormGroup>
      <ChipField
        label="Event filter — empty accepts every event"
        values={form.events}
        draft={form.eventsDraft}
        placeholder={eventPlaceholder(form.verifier)}
        help={
          <>
            An entry without a dot matches every action of that type (<code>Comment</code> matches{' '}
            <code>Comment.create</code>).
          </>
        }
        onChange={(events, eventsDraft) => onChange({ ...form, events, eventsDraft })}
      />
      <FormGroup>
        <Label htmlFor={ids.when}>
          Run only when — one condition per line, all must hold; empty runs on every matching event
        </Label>
        <Textarea
          id={ids.when}
          value={form.when}
          minRows={3}
          placeholder="e.g. data.labels[].name contains bot"
          onValueChange={(value) => set('when', value)}
        />
        <FormGroup.Help>
          Each line is <code>path op value</code>. Ops: <code>eq</code>, <code>ne</code>,{' '}
          <code>in</code>, <code>contains</code>, <code>not_contains</code>, <code>exists</code>,{' '}
          <code>missing</code>. Use <code>[]</code> to look through a list (
          <code>data.labels[].name</code>).
        </FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor={ids.rate}>Rate limit — deliveries per hour, 1–10000</Label>
        <TextInput
          id={ids.rate}
          value={form.rate}
          inputMode="numeric"
          autoComplete="off"
          onValueChange={(value) => set('rate', value)}
        />
      </FormGroup>
      <span className="tw:flex tw:items-center tw:gap-2">
        <Checkbox
          id={ids.enabled}
          checked={form.enabled}
          onCheckedChange={(checked) => set('enabled', checked === true)}
        />
        <Label htmlFor={ids.enabled}>Enabled</Label>
      </span>
    </>
  )
}

export function TriggersSection({
  chrome,
  autonomy,
  inboundEnabled,
}: {
  chrome: SectionChrome
  autonomy: Autonomy
  inboundEnabled: boolean | null | undefined
}) {
  const queryClient = useQueryClient()
  const id = autonomy.target?.id ?? ''
  const slug = autonomy.target?.slug ?? ''
  const rows = autonomy.triggers.data
  const failure = autonomy.triggers.error ? loadFailure(autonomy.triggers.error) : null
  const [form, setForm] = useState<TriggerForm>(blankTriggerForm)
  const [error, setError] = useState('')
  const [creating, setCreating] = useState(false)
  const [revealed, setRevealed] = useState<Revealed | null>(null)
  const [asking, setAsking] = useState<Pending | null>(null)
  const [confirming, setConfirming] = useState(false)

  const reveal = (fresh: TriggerWithSecret) =>
    setRevealed({ name: fresh.name, secret: fresh.secret, fireUrl: fresh.fire_url })
  const withoutSecret = ({ secret: _secret, ...row }: TriggerWithSecret): Trigger => row

  const create = () => {
    const request = triggerRequest(form)
    if (request.error !== undefined) {
      setError(request.error)
      return
    }
    setCreating(true)
    setError('')
    autonomy.client
      .createTrigger(slug, request.body)
      .then((created) => {
        queryClient.setQueryData<Trigger[]>(autonomyKey(id, 'triggers'), (list) => [
          ...(list ?? []),
          withoutSecret(created),
        ])
        setForm(blankTriggerForm())
        reveal(created)
      })
      .catch((failure: unknown) =>
        setError(mutationError(failure, 'Could not add the trigger — try again.')),
      )
      .finally(() => setCreating(false))
  }

  const confirm = () => {
    if (!asking) return
    const { trigger } = asking
    setConfirming(true)
    const run =
      asking.kind === 'delete'
        ? autonomy.client
            .deleteTrigger(slug, trigger.id)
            .then(() =>
              queryClient.setQueryData<Trigger[]>(autonomyKey(id, 'triggers'), (list) =>
                list?.filter((row) => row.id !== trigger.id),
              ),
            )
        : autonomy.client.rotateTrigger(slug, trigger.id).then((fresh) => {
            queryClient.setQueryData<Trigger[]>(autonomyKey(id, 'triggers'), (list) =>
              list?.map((row) => (row.id === trigger.id ? withoutSecret(fresh) : row)),
            )
            reveal(fresh)
          })
    run
      .catch((failure: unknown) =>
        toast.error(
          `${asking.kind === 'delete' ? 'Could not delete the trigger' : 'Could not rotate the secret'}: ${mutationError(failure, 'try again')}`,
        ),
      )
      .finally(() => {
        setConfirming(false)
        setAsking(null)
      })
  }

  const atLimit = (rows?.length ?? 0) >= TRIGGER_LIMIT
  return (
    <BuilderSection
      {...chrome}
      title="Triggers"
      note="when something happens"
      summary={failure ? loadFailureSummary(failure) : triggersSummary(rows)}
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Signed webhooks from another system — GitHub, Linear, a script — that start one unattended
        run each. Changes here apply right away.
      </p>
      {failure ? (
        <SectionLoadFailure kind={failure} what="Triggers" />
      ) : !rows ? (
        <StateView state="loading" message="Loading triggers…" />
      ) : (
        <>
          {inboundEnabled === false && (
            <Note tone="warn">
              Inbound triggers are off on this instance: every fire URL answers <code>404</code>{' '}
              until an admin sets <code>agents.inbound_triggers.enabled</code>. New triggers cannot
              be created until then.
            </Note>
          )}
          {revealed && <RevealBox revealed={revealed} onDone={() => setRevealed(null)} />}
          {rows.length ? (
            rows.map((trigger) => (
              <TriggerRow
                key={trigger.id}
                autonomy={autonomy}
                trigger={trigger}
                onAsk={setAsking}
              />
            ))
          ) : (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              No triggers yet — add one below to let another system start this agent.
            </p>
          )}
          <BuilderItem title="Add a trigger">
            <TriggerFormFields form={form} onChange={setForm} />
            {error && (
              <Note tone="danger" role="alert">
                {error}
              </Note>
            )}
            <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-3">
              <Button
                variant="primary"
                disabled={creating}
                disabledReason={
                  atLimit ? `An agent can have at most ${TRIGGER_LIMIT} triggers.` : undefined
                }
                onClick={create}
              >
                {atLimit
                  ? `Limit reached (${TRIGGER_LIMIT})`
                  : creating
                    ? 'Creating…'
                    : 'Add trigger'}
              </Button>
              <span className="tw:text-sm tw:text-muted-foreground">
                The signing secret is shown once, right after you add it.
              </span>
            </span>
          </BuilderItem>
          <Note tone="neutral">
            Each delivery runs as <strong>you</strong>, like a scheduled run. The sender never gets
            the answer back — only a run id; you read the result under Runs.
          </Note>
        </>
      )}
      <ConfirmAction
        open={!!asking}
        title={
          asking?.kind === 'rotate'
            ? `Rotate the secret of “${asking.trigger.name}”?`
            : `Delete trigger “${asking?.trigger.name ?? ''}”?`
        }
        body={
          asking?.kind === 'rotate'
            ? 'The current secret stops verifying immediately — deliveries fail until the sender has the new one.'
            : 'Its fire URL answers 404 from now on. Runs it already started are unaffected.'
        }
        confirmLabel={asking?.kind === 'rotate' ? 'Rotate secret' : 'Delete trigger'}
        busy={confirming}
        onCancel={() => setAsking(null)}
        onConfirm={confirm}
      />
    </BuilderSection>
  )
}
