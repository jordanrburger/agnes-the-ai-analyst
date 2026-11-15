import { Alert, Button, FormGroup, Label, PasswordInput, Select } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useState, type ReactNode } from 'react'
import {
  AppLink,
  ConfirmAction,
  CopyValue,
  DialogShell,
  FactList,
  SidePanel,
  SidePanelSection,
  StateView,
  StatusMark,
  Timestamp,
  type Fact,
} from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { PEOPLE_KEY } from '../people/api'
import { ADMIN_DIRECTORY_KEY, directoryFailure } from './api'
import { settingHref } from './DirectorySettings'
import {
  DEPARTURE_GRACE_SETTING,
  PERSONIO,
  SCIM,
  WORKDAY,
  hostOf,
  hrApi,
  hrSourceKey,
  intervalOf,
  isHrKind,
  kindLabel,
  lastErrorText,
  nextRunAt,
  nextStep,
  type HrSourceConfig,
  type HrSourceSweep,
  type HrSourceTest,
} from './hrSources'
import { SYNC_SETTING, ageText, intervalText } from './SyncTab'

const SINCE_CHOICES = [
  { value: '1', label: 'The last hour' },
  { value: '24', label: 'The last 24 hours' },
  { value: '168', label: 'The last 7 days' },
  { value: '720', label: 'The last 30 days' },
]

const DELIVERY_OPTIONS = [
  { value: 'webhook', label: 'Webhooks, plus a daily check' },
  { value: 'daily', label: 'A daily check only' },
]

function Body({ children }: { children: ReactNode }) {
  return <div className="tw:flex tw:flex-col tw:gap-3">{children}</div>
}

function when(value: string | null | undefined): ReactNode {
  return value ? <Timestamp value={value} /> : 'Never'
}

function sentence(text: string): string {
  const first = text.charAt(0).toUpperCase() + text.slice(1)
  return /[.!?]$/.test(first) ? first : `${first}.`
}

function eventsText(counts: Record<string, number> | undefined): string {
  const accepted = counts?.accepted ?? 0
  const duplicate = counts?.duplicate ?? 0
  const ignored = counts?.ignored ?? 0
  const rejected = counts?.rejected ?? 0
  if (accepted + duplicate + ignored + rejected === 0) return 'None in the last 24 hours'
  const text = `${accepted} read, ${duplicate} repeated, ${ignored} ignored`
  return rejected > 0 ? `${text}, ${rejected} refused` : text
}

function sweepText(result: HrSourceSweep): string {
  if (result.blocked > 0 || result.failed > 0)
    return sentence(result.message ?? 'The read did not finish.')
  return `Read ${pluralize(result.read, 'person', 'people')}: ${result.created} new, ${result.updated} changed, ${result.unchanged} unchanged${
    result.gone > 0 ? `, ${result.gone} no longer listed` : ''
  }.`
}

function SecretDialog({
  name,
  kind,
  onClose,
  onSaved,
}: {
  name: string
  kind: string
  onClose: () => void
  onSaved: () => void
}) {
  const id = useId()
  const [value, setValue] = useState('')
  const [error, setError] = useState<string | undefined>()
  const save = useMutation({
    mutationFn: () => hrApi.setSecret(name, value),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: () => {
      toast.success('The secret is saved in the vault.')
      onSaved()
      onClose()
    },
    onError: (failure) => setError(directoryFailure(failure)),
  })
  const noun = kind === WORKDAY ? 'password' : 'client secret'
  return (
    <DialogShell
      open
      title={`Replace the ${noun}`}
      body={`The new ${noun} goes to the secret vault. Nothing ever shows it again.`}
      initialFocusId={id}
      error={error}
      onDismiss={() => {
        if (!save.isPending) onClose()
      }}
      actions={
        <>
          <Button type="button" variant="invisible" disabled={save.isPending} onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={save.isPending || value === ''}
            disabledReason={value === '' ? `Enter the new ${noun} first` : undefined}
            isLoading={save.isPending}
            onClick={() => {
              setError(undefined)
              save.mutate()
            }}
          >
            Save
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor={id}>{noun.charAt(0).toUpperCase() + noun.slice(1)}</Label>
        <PasswordInput
          id={id}
          autoComplete="new-password"
          value={value}
          maxLength={4000}
          onValueChange={setValue}
        />
      </FormGroup>
    </DialogShell>
  )
}

function RedeliverDialog({
  name,
  onClose,
  onDone,
}: {
  name: string
  onClose: () => void
  onDone: () => void
}) {
  const [hours, setHours] = useState('24')
  const [error, setError] = useState<string | undefined>()
  const run = useMutation({
    mutationFn: () =>
      hrApi.redeliver(name, new Date(Date.now() - Number(hours) * 3_600_000).toISOString()),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: (result) => {
      toast.success(
        result.total === null || result.total === undefined
          ? 'Personio is resending the events. Repeats change nothing.'
          : `Personio resends ${pluralize(result.total, 'event')}. Repeats change nothing.`,
      )
      onDone()
      onClose()
    },
    onError: (failure) => setError(directoryFailure(failure)),
  })
  return (
    <DialogShell
      open
      title="Resend events since…"
      body="Personio sends again the events from this far back. An event Agnes already applied is recognised and changes nothing."
      error={error}
      onDismiss={() => {
        if (!run.isPending) onClose()
      }}
      actions={
        <>
          <Button type="button" variant="invisible" disabled={run.isPending} onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            isLoading={run.isPending}
            disabled={run.isPending}
            onClick={() => {
              setError(undefined)
              run.mutate()
            }}
          >
            Resend events
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label>Resend events from</Label>
        <Select
          aria-label="Resend events from"
          items={SINCE_CHOICES}
          value={hours}
          onValueChange={setHours}
        />
        <FormGroup.Help>
          Personio keeps events for 30 days and resends up to 500 an hour.
        </FormGroup.Help>
      </FormGroup>
    </DialogShell>
  )
}

type Area = 'connection' | 'sweeps' | 'webhook'

type Dialog = 'secret' | 'redeliver' | 'remove-webhook' | 'rotate' | null

export function HrSourcePanel({
  name,
  syncOff,
  graceDays,
  onClose,
  onRemove,
}: {
  name: string
  syncOff: boolean
  graceDays: number | null
  onClose: () => void
  onRemove: (name: string, people: number) => void
}) {
  const queryClient = useQueryClient()
  const [dialog, setDialog] = useState<Dialog>(null)
  const [tested, setTested] = useState<HrSourceTest | null>(null)
  const [swept, setSwept] = useState<HrSourceSweep | null>(null)
  const [issuedUntil, setIssuedUntil] = useState<string | null>(null)
  const [problem, setProblem] = useState<{ area: Area; text: string } | null>(null)
  const config = useQuery({ queryKey: hrSourceKey(name), queryFn: () => hrApi.get(name) })
  const data = config.data
  const kind = data?.kind

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
    void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
  }
  const failed = (area: Area) => (failure: unknown) =>
    setProblem({ area, text: directoryFailure(failure) })

  const test = useMutation({
    mutationFn: () => hrApi.test(name),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onMutate: () => setProblem(null),
    onSuccess: (result) => setTested(result),
    onError: failed('connection'),
  })
  const sweep = useMutation({
    mutationFn: () => hrApi.sweep(name),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onMutate: () => setProblem(null),
    onSuccess: (result) => {
      setSwept(result)
      refresh()
    },
    onError: failed('sweeps'),
  })
  const register = useMutation({
    mutationFn: () => hrApi.registerWebhook(name),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onMutate: () => setProblem(null),
    onSuccess: (result) => {
      toast.success(
        result.is_delivered === true
          ? 'The webhook is registered and Personio reached Agnes.'
          : (result.message ??
              'The webhook is registered, but Personio did not confirm a delivery.'),
      )
      refresh()
    },
    onError: failed('webhook'),
  })
  const ping = useMutation({
    mutationFn: () => hrApi.pingWebhook(name),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onMutate: () => setProblem(null),
    onSuccess: (result) => {
      toast.success(
        result.is_delivered
          ? 'Personio reached Agnes.'
          : `Personio did not reach Agnes${result.status_code ? ` (answer ${result.status_code})` : ''}.`,
      )
      refresh()
    },
    onError: failed('webhook'),
  })
  const rotate = useMutation({
    mutationFn: () => hrApi.rotateWebhook(name),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onMutate: () => setProblem(null),
    onSuccess: () => {
      toast.success(
        'The signing secret is rotated. For 7 days Personio signs with the old and the new one.',
      )
      setDialog(null)
      refresh()
    },
    onError: (failure) => {
      setDialog(null)
      failed('webhook')(failure)
    },
  })
  const unregister = useMutation({
    mutationFn: () => hrApi.removeWebhook(name),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onMutate: () => setProblem(null),
    onSuccess: () => {
      toast.success('The webhook is removed. The daily check keeps reading.')
      setDialog(null)
      refresh()
    },
    onError: (failure) => {
      setDialog(null)
      failed('webhook')(failure)
    },
  })
  const delivery = useMutation({
    mutationFn: (value: string) => hrApi.update(name, { delivery: value as 'webhook' | 'daily' }),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onMutate: () => setProblem(null),
    onSuccess: refresh,
    onError: failed('webhook'),
  })

  const busy =
    test.isPending ||
    sweep.isPending ||
    register.isPending ||
    ping.isPending ||
    rotate.isPending ||
    unregister.isPending
  const issueToken = async (): Promise<string> => {
    const token = await hrApi.issueToken(name)
    setIssuedUntil(token.expires_at)
    refresh()
    return token.token
  }

  const header = data && isHrKind(data.kind) ? kindLabel(data.kind) : 'Source'

  return (
    <SidePanel
      open
      onOpenChange={(open) => !open && onClose()}
      title={name}
      subtitle={`${header} source`}
      lockEscape={dialog !== null}
      footer={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Close
          </Button>
          <Button
            type="button"
            variant="danger"
            disabled={!data}
            disabledReason={data ? undefined : 'The source is still loading'}
            onClick={() => data && onRemove(name, data.row_count)}
          >
            Remove source
          </Button>
        </>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-6">
        {config.isPending && <StateView state="loading" message="Loading the source…" />}
        {config.isError && (
          <StateView
            state="failed"
            message={`The source did not load. ${directoryFailure(config.error)}`}
            action={
              <Button variant="secondary" onClick={() => void config.refetch()}>
                Try again
              </Button>
            }
          />
        )}
        {data && kind === SCIM && (
          <ScimSections
            data={data}
            graceDays={graceDays}
            issuedUntil={issuedUntil}
            issueToken={issueToken}
          />
        )}
        {data && kind !== SCIM && (
          <>
            <SidePanelSection
              title="Connection"
              description={`How Agnes reaches ${kind === WORKDAY ? 'Workday' : 'Personio'}.`}
            >
              <Body>
                <FactList
                  layout="properties"
                  wrapLabels
                  label="Connection"
                  facts={connectionFacts(data)}
                />
                <div className="tw:flex tw:flex-wrap tw:gap-2">
                  <Button
                    type="button"
                    variant="secondary"
                    isLoading={test.isPending}
                    disabled={busy}
                    onClick={() => {
                      setTested(null)
                      test.mutate()
                    }}
                  >
                    Test connection
                  </Button>
                  <Button
                    type="button"
                    variant="invisible"
                    disabled={busy}
                    onClick={() => setDialog('secret')}
                  >
                    {data.secret_set
                      ? kind === WORKDAY
                        ? 'Replace password'
                        : 'Replace secret'
                      : kind === WORKDAY
                        ? 'Set password'
                        : 'Set secret'}
                  </Button>
                </div>
                {tested && <TestOutcome result={tested} />}
                {problem?.area === 'connection' && <Alert variant="error">{problem.text}</Alert>}
              </Body>
            </SidePanelSection>
            <SidePanelSection
              title="Sweeps"
              description="Reads the whole source and follows renames, leavers and people no longer listed."
            >
              <Body>
                <FactList
                  layout="properties"
                  wrapLabels
                  label="Sweeps"
                  facts={sweepFacts(data, syncOff)}
                />
                {lastErrorText(data) && <LastError config={data} />}
                <div>
                  <Button
                    type="button"
                    variant="secondary"
                    isLoading={sweep.isPending}
                    disabled={busy || syncOff}
                    disabledReason={syncOff ? 'Directory sync is off' : undefined}
                    onClick={() => {
                      setSwept(null)
                      sweep.mutate()
                    }}
                  >
                    Sweep now
                  </Button>
                </div>
                {syncOff && (
                  <p className="tw:m-0 tw:text-sm">
                    Reading needs Directory sync. Turn on{' '}
                    <AppLink href={settingHref(SYNC_SETTING)}>
                      <code>{SYNC_SETTING}</code>
                    </AppLink>
                    .
                  </p>
                )}
                {problem?.area === 'sweeps' && <Alert variant="error">{problem.text}</Alert>}
                {swept && (
                  <Alert variant={swept.blocked > 0 || swept.failed > 0 ? 'error' : 'info'}>
                    {sweepText(swept)}
                    {swept.missing_scope
                      ? ` ${nextStep('permission_missing', swept.missing_scope)}`
                      : ''}
                  </Alert>
                )}
              </Body>
            </SidePanelSection>
            {kind === PERSONIO && (
              <SidePanelSection
                title="Webhook"
                description="Personio tells Agnes about each change; the daily check catches what a delivery missed."
              >
                <Body>
                  <FactList
                    layout="properties"
                    wrapLabels
                    label="Webhook"
                    facts={[
                      {
                        label: 'Delivery',
                        value: DELIVERY_OPTIONS.find(
                          (o) => o.value === (data.delivery ?? 'webhook'),
                        )?.label,
                        edit: {
                          kind: 'menu',
                          options: DELIVERY_OPTIONS,
                          current: data.delivery ?? 'webhook',
                          onChange: (value) => delivery.mutate(value),
                        },
                      },
                      {
                        label: 'Webhook',
                        value: data.webhook_id ? (
                          <>
                            Registered <Timestamp value={data.webhook_registered_at ?? ''} />
                          </>
                        ) : (
                          'Not registered'
                        ),
                      },
                      { label: 'Last event', value: when(data.last_event_at) },
                      { label: 'Last ping', value: when(data.last_ping_at) },
                      {
                        label: 'Last 24 hours',
                        value: eventsText(data.events_24h),
                        tone: (data.events_24h?.rejected ?? 0) > 0 ? 'warn' : undefined,
                      },
                    ]}
                  />
                  <div className="tw:flex tw:flex-wrap tw:gap-2">
                    {data.webhook_id ? (
                      <>
                        <Button
                          type="button"
                          variant="secondary"
                          isLoading={ping.isPending}
                          disabled={busy}
                          onClick={() => ping.mutate()}
                        >
                          Ping
                        </Button>
                        <Button
                          type="button"
                          variant="secondary"
                          disabled={busy}
                          onClick={() => setDialog('rotate')}
                        >
                          Rotate secret
                        </Button>
                        <Button
                          type="button"
                          variant="secondary"
                          disabled={busy}
                          onClick={() => setDialog('redeliver')}
                        >
                          Resend events since…
                        </Button>
                        <Button
                          type="button"
                          variant="invisible"
                          disabled={busy}
                          onClick={() => setDialog('remove-webhook')}
                        >
                          Remove webhook
                        </Button>
                      </>
                    ) : (
                      <Button
                        type="button"
                        variant="secondary"
                        isLoading={register.isPending}
                        disabled={busy || !data.secret_set}
                        disabledReason={!data.secret_set ? 'Set the secret first' : undefined}
                        onClick={() => register.mutate()}
                      >
                        Register webhook
                      </Button>
                    )}
                  </div>
                  {problem?.area === 'webhook' && <Alert variant="error">{problem.text}</Alert>}
                  {!data.webhook_id && (
                    <p className="tw:m-0 tw:text-sm">
                      Registering needs <code>server.public_url</code> and a client allowed to write
                      webhooks. If this instance cannot be reached from the internet, choose the
                      daily check only.
                    </p>
                  )}
                </Body>
              </SidePanelSection>
            )}
            <DeparturePolicy graceDays={graceDays} />
          </>
        )}
      </div>
      {dialog === 'secret' && data && (
        <SecretDialog
          name={name}
          kind={data.kind}
          onClose={() => setDialog(null)}
          onSaved={refresh}
        />
      )}
      {dialog === 'redeliver' && (
        <RedeliverDialog name={name} onClose={() => setDialog(null)} onDone={refresh} />
      )}
      <ConfirmAction
        open={dialog === 'rotate'}
        tone="primary"
        title="Rotate the signing secret?"
        body="Personio makes a new secret and Agnes stores it at once. For 7 days Personio signs with both, so no delivery is refused during the switch."
        confirmLabel="Rotate secret"
        busyLabel="Rotating…"
        busy={rotate.isPending}
        onCancel={() => setDialog(null)}
        onConfirm={() => rotate.mutate()}
      />
      <ConfirmAction
        open={dialog === 'remove-webhook'}
        title="Remove the webhook?"
        body="Personio stops sending changes and later deliveries are refused. The daily check keeps reading, so changes arrive within a day."
        confirmLabel="Remove webhook"
        busyLabel="Removing…"
        busy={unregister.isPending}
        onCancel={() => setDialog(null)}
        onConfirm={() => unregister.mutate()}
      />
    </SidePanel>
  )
}

function connectionFacts(config: HrSourceConfig): Fact[] {
  const secret = config.secret_set ? 'Set in the vault' : 'Not set'
  const facts: Fact[] = [
    { label: 'Kind', value: isHrKind(config.kind) ? kindLabel(config.kind) : config.kind },
  ]
  facts.push({
    label: 'Host',
    value: hostOf(config.base_url) ?? (config.kind === PERSONIO ? 'Personio’s public API' : '—'),
  })
  if (config.kind === WORKDAY) {
    facts.push({ label: 'Tenant', value: config.tenant ?? '—' })
    facts.push({ label: 'User', value: config.username ?? '—' })
  }
  if (config.kind === PERSONIO) {
    facts.push({ label: 'Client id', value: config.client_id ?? '—' })
    if (config.company_id) facts.push({ label: 'Company id', value: config.company_id })
  }
  facts.push({
    label: config.kind === WORKDAY ? 'Password' : 'Client secret',
    value: secret,
    tone: config.secret_set ? undefined : 'warn',
  })
  return facts
}

function sweepFacts(config: HrSourceConfig, syncOff: boolean): Fact[] {
  const next = nextRunAt(config)
  const every = intervalOf(config)
  const facts: Fact[] = [
    { label: 'Last sweep', value: when(config.last_sweep_at) },
    {
      label: 'Next run',
      value: syncOff ? (
        'Waiting for Directory sync'
      ) : next ? (
        <Timestamp value={next.toISOString()} />
      ) : (
        '—'
      ),
    },
  ]
  if (every !== null) facts.push({ label: 'Schedule', value: intervalText(every) })
  if (config.kind === PERSONIO)
    facts.push({ label: 'Daily check', value: `${config.daily_check_at ?? '03:00'} UTC` })
  if (config.last_check_at)
    facts.push({
      label: 'Last check',
      value: ageText(Math.max(0, (Date.now() - Date.parse(config.last_check_at)) / 1000)),
    })
  facts.push({
    label: 'People',
    value: pluralize(config.row_count, 'person', 'people'),
  })
  if (config.unmatched > 0)
    facts.push({
      label: 'Unmatched',
      value: (
        <>
          {pluralize(config.unmatched, 'person', 'people')} to link ·{' '}
          <AppLink href="/admin/directory?tab=review#unmatched">Open Review</AppLink>
        </>
      ),
    })
  return facts
}

function LastError({ config }: { config: HrSourceConfig }) {
  const said = lastErrorText(config)
  return (
    <p className="tw:m-0 tw:text-sm">
      <StatusMark quiet tone="failed" /> {sentence(said ?? '')}{' '}
      {nextStep(config.last_error, config.missing_scope)}
    </p>
  )
}

function TestOutcome({ result }: { result: HrSourceTest }) {
  if (!result.ok) {
    const said = result.error?.message?.trim()
    return (
      <Alert variant="error">
        {said ? `${sentence(said)} ` : ''}
        {nextStep(result.error?.code, result.error?.missing_scope)}
      </Alert>
    )
  }
  const facts: Fact[] =
    result.people?.map((person) => ({
      label: person.name || person.email || person.key,
      key: person.key,
      value: [
        person.title,
        person.unit?.join(' / '),
        person.status !== 'active' ? person.status : null,
      ]
        .filter(Boolean)
        .join(' · '),
    })) ?? []
  return (
    <>
      <p className="tw:m-0 tw:text-sm">
        {`Connected. The first ${pluralize(facts.length, 'person', 'people')} it lists:`}
      </p>
      <FactList layout="properties" wrapLabels label="People read" facts={facts} />
    </>
  )
}

function DeparturePolicy({ graceDays }: { graceDays: number | null }) {
  return (
    <SidePanelSection
      title="Departure policy"
      description="A person this source marks as having left stays in the chart, counts and search for the grace period."
    >
      <Body>
        <FactList
          layout="properties"
          label="Departure policy"
          facts={[
            {
              label: 'Departure grace',
              value: (
                <>
                  {graceDays === null ? '30 days by default' : pluralize(graceDays, 'day')} ·{' '}
                  <AppLink href={settingHref(DEPARTURE_GRACE_SETTING)}>Change</AppLink>
                </>
              ),
            },
          ]}
        />
      </Body>
    </SidePanelSection>
  )
}

function ScimSections({
  data,
  graceDays,
  issuedUntil,
  issueToken,
}: {
  data: HrSourceConfig
  graceDays: number | null
  issuedUntil: string | null
  issueToken: () => Promise<string>
}) {
  const pushed = data.last_event_at ?? data.last_sweep_at
  const [confirming, setConfirming] = useState<{
    proceed: () => void
    cancel: () => void
  } | null>(null)
  const hasToken = (data.scim_users ?? 0) > 0 || Boolean(pushed) || issuedUntil !== null
  const obtain = hasToken
    ? () =>
        new Promise<string>((resolve, reject) => {
          setConfirming({
            proceed: () => {
              setConfirming(null)
              issueToken().then(resolve, reject)
            },
            cancel: () => {
              setConfirming(null)
              reject(new Error('cancelled'))
            },
          })
        })
    : issueToken
  return (
    <>
      <ConfirmAction
        open={confirming !== null}
        tone="primary"
        title="Issue a new token?"
        body="The current token stops working at once. Your identity provider cannot provision people until you paste the new token into it."
        confirmLabel="Issue new token"
        busy={false}
        onCancel={() => confirming?.cancel()}
        onConfirm={() => confirming?.proceed()}
      />
      <SidePanelSection
        title="Connection"
        description="Your identity provider pushes people to this address."
      >
        <Body>
          <FactList
            layout="properties"
            wrapLabels
            label="Connection"
            facts={[
              { label: 'Kind', value: 'SCIM' },
              {
                label: 'Users pushed',
                value: data.scim_users ? pluralize(data.scim_users, 'user') : 'None yet',
              },
              { label: 'Last push', value: when(pushed) },
            ]}
          />
          {data.scim_endpoint && <CopyValue label="SCIM address" value={data.scim_endpoint} />}
          {lastErrorText(data) && <LastError config={data} />}
        </Body>
      </SidePanelSection>
      <SidePanelSection
        title="Token"
        description="The bearer token your identity provider sends. It works at the SCIM address for this source only."
      >
        <Body>
          <Alert variant="warning">
            The token is shown once. Copy it now and give it to your identity provider. Issuing a
            new token revokes the earlier one, so the provider stops until you give it the new one.
          </Alert>
          <CopyValue
            label="Issue a new token and copy it"
            pendingLabel="Issuing…"
            copiedLabel="Token copied"
            revealLabel="Show it once"
            revealTitle="Copy the token now"
            revealHint="Select it and copy it. It will not be shown again."
            obtainFailedText="No new token was issued. Try again if you still want one."
            obtain={obtain}
          />
          <p className="tw:m-0 tw:text-sm">
            {issuedUntil ? (
              <>
                The new token expires <Timestamp value={issuedUntil} />.
              </>
            ) : (
              'A token lasts 365 days. Agnes does not show when an earlier token was issued or last used.'
            )}
          </p>
        </Body>
      </SidePanelSection>
      <DeparturePolicy graceDays={graceDays} />
    </>
  )
}
