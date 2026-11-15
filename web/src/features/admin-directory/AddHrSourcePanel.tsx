import { Alert, FormGroup, Label, PasswordInput, Select, TextInput } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useId, useState, type ReactNode } from 'react'
import { CopyValue, FactList, PanelSteps, type Fact } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { PEOPLE_KEY } from '../people/api'
import { ADMIN_DIRECTORY_KEY, directoryFailure } from './api'
import {
  DEFAULT_DAILY_CHECK,
  PERSONIO,
  SCIM,
  WORKDAY,
  hrApi,
  kindLabel,
  nextStep,
  type HrKind,
  type HrSourceCreate,
  type HrSourceTest,
} from './hrSources'

const NAME_PATTERN = /^[a-z][a-z0-9-]{0,39}$/
const TIME_PATTERN = /^([01]\d|2[0-3]):[0-5]\d$/
const NAME_RULE =
  'Name the source with 1 to 40 lowercase letters, digits or hyphens, starting with a letter.'

const DELIVERIES = [
  { value: 'webhook', label: 'Webhooks, plus a daily check' },
  { value: 'daily', label: 'A daily check only' },
]

const SUBTITLES: Record<HrKind, string> = {
  [WORKDAY]:
    'Reads managers, units, titles and leavers through an Integration System User. You test the connection before the first read.',
  [PERSONIO]:
    'Reads managers, units, titles and leavers through an API client. You test the connection before the first read.',
  [SCIM]: 'Your identity provider pushes people here. You give it an address and a one-time token.',
}

function testFailure(result: HrSourceTest): string {
  const error = result.error
  const said = error?.message?.trim()
  const step = nextStep(error?.code, error?.missing_scope)
  return said ? `${sentence(said)} ${step}` : step
}

function sentence(text: string): string {
  const first = text.charAt(0).toUpperCase() + text.slice(1)
  return /[.!?]$/.test(first) ? first : `${first}.`
}

function testedFacts(result: HrSourceTest): Fact[] {
  return (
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
  )
}

function Column({ children }: { children: ReactNode }) {
  return <div className="tw:flex tw:flex-col tw:gap-3 tw:pt-3">{children}</div>
}

export function AddHrSourcePanel({
  kind,
  open,
  onOpenChange,
}: {
  kind: HrKind
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const queryClient = useQueryClient()
  const ids = useId()
  const label = kindLabel(kind)
  const [name, setName] = useState<string>(
    kind === SCIM ? 'scim' : kind === PERSONIO ? 'personio' : 'workday',
  )
  const [baseUrl, setBaseUrl] = useState('')
  const [tenant, setTenant] = useState('')
  const [username, setUsername] = useState('')
  const [clientId, setClientId] = useState('')
  const [companyId, setCompanyId] = useState('')
  const [secret, setSecret] = useState('')
  const [delivery, setDelivery] = useState<'webhook' | 'daily'>('webhook')
  const [dailyAt, setDailyAt] = useState(DEFAULT_DAILY_CHECK)
  const [created, setCreated] = useState<string | null>(null)
  const [tested, setTested] = useState<HrSourceTest | null>(null)
  const [endpoint, setEndpoint] = useState<string | null>(null)

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
    void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
  }

  const connectionProblem = (): string | null => {
    const clean = name.trim()
    if (!NAME_PATTERN.test(clean)) return NAME_RULE
    if (kind === WORKDAY) {
      if (!/^https:\/\//i.test(baseUrl.trim()))
        return 'Enter the web-services address of your Workday tenant, starting with https://.'
      if (tenant.trim() === '') return 'Enter the tenant name.'
      if (username.trim() === '') return 'Enter the Integration System User, written name@tenant.'
      if (created === null && secret === '') return 'Enter the Integration System User’s password.'
    }
    if (kind === PERSONIO) {
      if (clientId.trim() === '') return 'Enter the API client id.'
      if (created === null && secret === '') return 'Enter the API client secret.'
      if (baseUrl.trim() !== '' && !/^https:\/\//i.test(baseUrl.trim()))
        return 'The address must start with https://.'
    }
    return null
  }

  const deliveryProblem = (): string | null => {
    return TIME_PATTERN.test(dailyAt) ? null : 'Enter the time of the daily check as hh:mm, in UTC.'
  }

  const fields = (): Omit<HrSourceCreate, 'name' | 'kind' | 'secret'> => ({
    ...(baseUrl.trim() !== '' && { base_url: baseUrl.trim() }),
    ...(kind === WORKDAY && { tenant: tenant.trim(), username: username.trim() }),
    ...(kind === PERSONIO && {
      client_id: clientId.trim(),
      ...(companyId.trim() !== '' && { company_id: companyId.trim() }),
      delivery,
      daily_check_at: dailyAt,
    }),
  })

  const save = async (): Promise<string | null> => {
    try {
      if (created === null) {
        await hrApi.create({
          name: name.trim(),
          kind,
          ...fields(),
          ...(secret !== '' && { secret }),
        })
        setCreated(name.trim())
        setSecret('')
        refresh()
      } else {
        await hrApi.update(created, fields())
        if (secret !== '') await hrApi.setSecret(created, secret)
        setSecret('')
        refresh()
      }
      return null
    } catch (failure) {
      return directoryFailure(failure)
    }
  }

  const runTest = async (): Promise<string | null> => {
    const source = created ?? name.trim()
    try {
      const result = await hrApi.test(source)
      if (!result.ok) return testFailure(result)
      setTested(result)
      return null
    } catch (failure) {
      return directoryFailure(failure)
    }
  }

  const issueToken = async (): Promise<string> => {
    const source = created ?? name.trim()
    const issued = await hrApi.issueToken(source)
    setEndpoint(issued.scim_endpoint)
    return issued.token
  }

  const connection = (
    <>
      <FormGroup>
        <Label htmlFor={`${ids}-name`}>Name</Label>
        <TextInput
          id={`${ids}-name`}
          autoComplete="off"
          value={name}
          disabled={created !== null}
          onValueChange={setName}
        />
        <FormGroup.Help>
          How the source is named in the source order. Lowercase letters, digits and hyphens.
        </FormGroup.Help>
      </FormGroup>
      {kind === WORKDAY && (
        <>
          <FormGroup>
            <Label htmlFor={`${ids}-url`}>Web-services address</Label>
            <TextInput
              id={`${ids}-url`}
              autoComplete="off"
              placeholder="https://services1.myworkday.com"
              value={baseUrl}
              onValueChange={setBaseUrl}
            />
            <FormGroup.Help>The host of your tenant’s data center, with https://.</FormGroup.Help>
          </FormGroup>
          <FormGroup>
            <Label htmlFor={`${ids}-tenant`}>Tenant</Label>
            <TextInput
              id={`${ids}-tenant`}
              autoComplete="off"
              value={tenant}
              onValueChange={setTenant}
            />
          </FormGroup>
          <FormGroup>
            <Label htmlFor={`${ids}-user`}>Integration System User</Label>
            <TextInput
              id={`${ids}-user`}
              autoComplete="off"
              placeholder="isu_agnes@tenant"
              value={username}
              onValueChange={setUsername}
            />
          </FormGroup>
        </>
      )}
      {kind === PERSONIO && (
        <>
          <FormGroup>
            <Label htmlFor={`${ids}-client`}>API client id</Label>
            <TextInput
              id={`${ids}-client`}
              autoComplete="off"
              value={clientId}
              onValueChange={setClientId}
            />
          </FormGroup>
          <FormGroup>
            <Label htmlFor={`${ids}-url`}>API address</Label>
            <TextInput
              id={`${ids}-url`}
              autoComplete="off"
              placeholder="https://api.personio.de"
              value={baseUrl}
              onValueChange={setBaseUrl}
            />
            <FormGroup.Help>Leave empty to use Personio’s public API.</FormGroup.Help>
          </FormGroup>
          <FormGroup>
            <Label htmlFor={`${ids}-company`}>Company id (optional)</Label>
            <TextInput
              id={`${ids}-company`}
              autoComplete="off"
              value={companyId}
              onValueChange={setCompanyId}
            />
            <FormGroup.Help>
              With a company id set, a webhook for another company is refused.
            </FormGroup.Help>
          </FormGroup>
        </>
      )}
      {kind !== SCIM && (
        <FormGroup>
          <Label htmlFor={`${ids}-secret`}>
            {kind === WORKDAY ? 'Password' : 'API client secret'}
          </Label>
          <PasswordInput
            id={`${ids}-secret`}
            autoComplete="new-password"
            value={secret}
            maxLength={4000}
            onValueChange={setSecret}
          />
          <FormGroup.Help>
            {created !== null
              ? 'Saved in the secret vault. Type a new one only to replace it.'
              : 'Goes to the secret vault. Nothing ever shows it again.'}
          </FormGroup.Help>
        </FormGroup>
      )}
      {kind === SCIM && (
        <Alert variant="info">
          A SCIM source never provisions groups. A person your identity provider deactivates is
          marked as having left; deleting one removes them from this source only.
        </Alert>
      )}
    </>
  )

  const deliveryStep = (
    <>
      <FormGroup>
        <Label>How Agnes follows Personio</Label>
        <Select
          aria-label="How Agnes follows Personio"
          items={DELIVERIES}
          value={delivery}
          onValueChange={(value) => setDelivery(value === 'daily' ? 'daily' : 'webhook')}
        />
        <FormGroup.Help>
          {delivery === 'webhook'
            ? 'Personio tells Agnes about each change and Agnes re-reads that person. You register the webhook from the source once it is added; it needs this instance reachable from the internet and server.public_url set.'
            : 'Use this when Personio cannot reach this instance. Agnes reads everyone once a day.'}
        </FormGroup.Help>
      </FormGroup>
      <FormGroup>
        <Label htmlFor={`${ids}-daily`}>Daily check at (UTC)</Label>
        <TextInput
          id={`${ids}-daily`}
          autoComplete="off"
          placeholder={DEFAULT_DAILY_CHECK}
          value={dailyAt}
          onValueChange={setDailyAt}
        />
        <FormGroup.Help>
          The daily check reads everyone and catches a missed webhook or a person who was deleted.
        </FormGroup.Help>
      </FormGroup>
    </>
  )

  const tokenStep = (
    <Column>
      <p>
        Give your identity provider the SCIM address and a token. The token works for this source
        only; issuing another one later replaces it.
      </p>
      <Alert variant="warning">
        The token is shown once. It goes to your clipboard when you issue it: paste it into your
        identity provider before you leave this step.
      </Alert>
      <CopyValue
        label="Issue a token and copy it"
        pendingLabel="Issuing…"
        copiedLabel="Token copied"
        revealLabel="Show it once"
        revealTitle="Copy the token now"
        revealHint="Select it and copy it. It will not be shown again."
        obtainFailedText="The token could not be issued. Try again."
        obtain={issueToken}
      />
      {endpoint && <CopyValue label="SCIM address" value={endpoint} />}
    </Column>
  )

  const testStep =
    kind === SCIM ? (
      <p>
        Agnes checks that the source is ready for your identity provider. No people arrive until the
        provider is set up and pushes them.
      </p>
    ) : (
      <p>
        Agnes reads five people from {label} and shows them. Nothing is stored by the test. A
        failure shows {label}’s own message and what to do next.
      </p>
    )

  const resultBody =
    tested === null ? null : kind === SCIM ? (
      <Column>
        <p>
          {tested.scim_users
            ? `${pluralize(tested.scim_users, 'user')} pushed so far.`
            : 'No user has been pushed yet. They arrive once your identity provider is set up.'}
        </p>
        {(tested.scim_endpoint ?? endpoint) && (
          <CopyValue label="SCIM address" value={(tested.scim_endpoint ?? endpoint) as string} />
        )}
      </Column>
    ) : (
      <Column>
        <p>
          {`Connected. ${label} answered with ${pluralize(tested.people?.length ?? 0, 'person', 'people')} on ${pluralize(tested.requests, 'request')}.`}
        </p>
        <FactList layout="properties" wrapLabels label="People read" facts={testedFacts(tested)} />
        <p>
          The first full read runs on schedule, or from Sweep now on the source. Reading needs
          Directory sync to be on.
        </p>
      </Column>
    )

  const steps =
    kind === WORKDAY
      ? [
          {
            label: 'Connection',
            body: connection,
            validate: () => connectionProblem() ?? save(),
            submitLabel: 'Save and continue',
            busyLabel: 'Saving…',
          },
          {
            label: 'Test',
            body: testStep,
            validate: runTest,
            submitLabel: 'Test connection',
            busyLabel: 'Reading…',
          },
        ]
      : kind === PERSONIO
        ? [
            { label: 'Connection', body: connection, validate: connectionProblem },
            {
              label: 'Delivery',
              body: deliveryStep,
              validate: () => deliveryProblem() ?? save(),
              submitLabel: 'Save and continue',
              busyLabel: 'Saving…',
            },
            {
              label: 'Test',
              body: testStep,
              validate: runTest,
              submitLabel: 'Test connection',
              busyLabel: 'Reading…',
            },
          ]
        : [
            {
              label: 'Source',
              body: connection,
              validate: () => (created !== null ? null : (connectionProblem() ?? save())),
              submitLabel: 'Add the source',
              busyLabel: 'Adding…',
            },
            { label: 'Token', body: tokenStep },
            {
              label: 'Check',
              body: testStep,
              validate: runTest,
              submitLabel: 'Check the source',
              busyLabel: 'Checking…',
            },
          ]

  return (
    <PanelSteps
      open={open}
      onOpenChange={onOpenChange}
      title={`Add ${label}`}
      subtitle={SUBTITLES[kind]}
      label={`${label} steps`}
      dirty={created === null && (secret !== '' || clientId !== '' || baseUrl !== '')}
      steps={steps}
      finishLabel="Done"
      busyLabel="Finishing…"
      onFinish={() => {
        refresh()
        return null
      }}
      result={{ label: 'Connected', body: resultBody, doneLabel: 'Done' }}
    />
  )
}
