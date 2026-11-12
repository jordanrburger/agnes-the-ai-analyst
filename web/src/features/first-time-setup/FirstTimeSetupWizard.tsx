import { Button } from '@keboola/design'
import { useMemo, useState, type FormEvent, type ReactNode } from 'react'
import { AppLink, Note, PanelStepsIndicator } from '../../patterns'
import type { RegisterClient } from '../admin-tables/registerApi'
import { RegisterPanel, type RegisterForm } from '../admin-tables/RegisterPanel'
import { errorText, registerPicked } from '../admin-tables/register'
import { ConfirmationRequired, type FirstTimeSetupApi, type SourceSettings } from './api'
import {
  AdminStep,
  checkAdmin,
  checkSource,
  DataSourceStep,
  DEFAULT_SOURCE,
  type AdminFields,
} from './steps'
import { pluralize } from '../../patterns/pluralize'
import { LeaveGuard } from '../../patterns/leaveGuard'

const STEPS = ['Admin account', 'Data source', 'Tables', 'First sync'] as const
const ADMIN = 0
const SOURCE = 1
const TABLES = 2
const SYNC = 3

interface Props {
  brand: string
  client: FirstTimeSetupApi
  tablesClient: (token: string) => RegisterClient
}

/**
 * The setup wizard of an empty instance.
 *
 * - The admin's bearer token lives in state only; the browser gets no session.
 * - The last step sends the admin to /login to sign in with the new account.
 */
const LEAVE_COPY = {
  title: 'Leave the setup?',
  body: 'What you entered in these steps is lost. An admin account you already created stays, and you finish the setup in Admin after signing in.',
  confirmLabel: 'Leave',
}

export function FirstTimeSetupWizard({ brand, client, tablesClient }: Props) {
  const [step, setStep] = useState(ADMIN)
  const [skipped, setSkipped] = useState<number[]>([])
  const [token, setToken] = useState<string | null>(null)
  const [admin, setAdmin] = useState<AdminFields>({ email: '', password: '' })
  const [source, setSource] = useState<SourceSettings>(DEFAULT_SOURCE)
  const [confirm, setConfirm] = useState<ConfirmationRequired | null>(null)
  const [confirmations, setConfirmations] = useState<string[]>([])
  const [verified, setVerified] = useState(false)
  const [synced, setSynced] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [pending, setPending] = useState(false)
  const [browsing, setBrowsing] = useState(false)
  const [registerBusy, setRegisterBusy] = useState(false)
  const [registered, setRegistered] = useState<{
    count: number
    text: string
    failed: boolean
    warnings: string[]
  } | null>(null)
  const tables = useMemo(() => (token ? tablesClient(token) : null), [token, tablesClient])
  const unfinished = token === null ? admin.email !== '' || admin.password !== '' : !synced

  async function run(work: () => Promise<void>) {
    setError(null)
    setPending(true)
    try {
      await work()
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setPending(false)
    }
  }

  function go(next: number) {
    setError(null)
    setStep(next)
  }

  function createAdmin(event: FormEvent) {
    event.preventDefault()
    const invalid = checkAdmin(admin)
    if (invalid) return setError(invalid)
    void run(async () => {
      setToken(await client.createAdmin(admin.email, admin.password))
      go(SOURCE)
    })
  }

  function configure(flags: string[]) {
    if (!token) return
    const invalid = checkSource(source)
    if (invalid) return setError(invalid)
    setConfirm(null)
    void run(async () => {
      try {
        await client.configure(token, source, flags)
      } catch (err) {
        if (!(err instanceof ConfirmationRequired)) throw err
        setConfirmations(flags)
        setConfirm(err)
        return
      }
      setVerified(true)
      setSkipped([])
      go(TABLES)
    })
  }

  function skipSource() {
    setSkipped([SOURCE, TABLES])
    go(SYNC)
  }

  async function registerTables(form: RegisterForm) {
    if (!tables || form.tables.length === 0) return
    setRegisterBusy(true)
    const outcome = await registerPicked(tables, form, { sync: false })
    setRegisterBusy(false)
    const count = (registered?.count ?? 0) + outcome.registered.length
    const failure = outcome.failed[0]
    const tablesWord = pluralize(count, 'table')
    setRegistered({
      count,
      failed: failure !== undefined,
      text: failure
        ? `Registered ${tablesWord}. ${outcome.failed.length} could not be registered: ${errorText(failure.reason)} Browse again and pick them to retry, or continue and register them in Admin → Tables later.`
        : `Registered ${tablesWord}. The first sync starts in the next step.`,
      warnings: outcome.warnings,
    })
    setBrowsing(false)
  }

  function startSync() {
    if (!token) return
    void run(async () => {
      await client.startSync(token)
      setSynced(true)
    })
  }

  let body: ReactNode
  if (step === ADMIN) {
    body = (
      <StepForm
        dirty={unfinished}
        title={`Setup ${brand}`}
        lead="Create your admin account to get started."
        onSubmit={createAdmin}
      >
        <AdminStep value={admin} onChange={setAdmin} />
        <Button type="submit" isLoading={pending}>
          {pending ? 'Creating...' : 'Create Admin Account'}
        </Button>
      </StepForm>
    )
  } else if (step === SOURCE) {
    body = (
      <StepForm
        dirty={unfinished}
        title="Data Source"
        lead="Connect to your data source."
        onSubmit={(event) => {
          event.preventDefault()
          configure([])
        }}
      >
        <DataSourceStep value={source} onChange={setSource} />
        {confirm ? (
          <Note
            tone="warn"
            actions={[
              {
                label: 'Confirm',
                onClick: () => configure([...confirmations, confirm.flag]),
              },
              {
                label: 'Cancel',
                onClick: () => {
                  setConfirm(null)
                  setError('Cancelled — the data source was left unchanged.')
                },
              },
            ]}
          >
            {confirm.message}
          </Note>
        ) : null}
        <div className="tw:flex tw:gap-2">
          <Button type="submit" isLoading={pending}>
            {pending ? 'Verifying...' : 'Configure Data Source'}
          </Button>
          <Button type="button" variant="secondary" onClick={skipSource} disabled={pending}>
            Skip (configure later)
          </Button>
        </div>
      </StepForm>
    )
  } else if (step === TABLES) {
    const canBrowse = verified && tables !== null
    body = (
      <StepForm
        dirty={unfinished}
        title="Discover Tables"
        lead="Browse your data source and register the tables you want. Use “Select all” for the fast path."
      >
        {registered ? (
          <Note
            tone={
              registered.failed ? 'danger' : registered.warnings.length > 0 ? 'warn' : 'neutral'
            }
          >
            {[registered.text, ...registered.warnings].join(' ')}
          </Note>
        ) : verified ? (
          <Note tone="neutral">Connection verified!</Note>
        ) : null}
        {canBrowse ? null : (
          <Note tone="neutral">
            No table browser for this data source yet. Register tables in Admin → Tables once you're
            signed in to {brand}.
          </Note>
        )}
        <div className="tw:flex tw:gap-2">
          {canBrowse && (!registered?.count || registered.failed) ? (
            <>
              <Button type="button" onClick={() => setBrowsing(true)}>
                Browse tables
              </Button>
              <Button type="button" variant="secondary" onClick={() => go(SYNC)}>
                {registered?.count ? 'Continue' : 'Skip (register tables later)'}
              </Button>
            </>
          ) : (
            <Button type="button" onClick={() => go(SYNC)}>
              Continue
            </Button>
          )}
        </div>
        {tables && canBrowse ? (
          <RegisterPanel
            open={browsing}
            source={source.dataSource}
            onOpenChange={setBrowsing}
            client={tables}
            busy={registerBusy}
            onSubmit={(form) => void registerTables(form)}
          />
        ) : null}
      </StepForm>
    )
  } else {
    body = (
      <StepForm
        dirty={unfinished}
        title="Almost Done"
        lead={`Start syncing data and open ${brand}.`}
      >
        {synced ? (
          <>
            <Note tone="neutral">Sync started! Sign in with the admin account you created.</Note>
            <div>
              <Button asChild>
                <AppLink href="/login">Sign in to {brand}</AppLink>
              </Button>
            </div>
          </>
        ) : (
          <div>
            <Button type="button" onClick={startSync} isLoading={pending}>
              {pending ? 'Starting sync...' : 'Start First Sync'}
            </Button>
          </div>
        )}
      </StepForm>
    )
  }

  return (
    <div className="container container--narrow">
      <div className="card tw:flex tw:flex-col tw:gap-6">
        <PanelStepsIndicator
          label="Setup progress"
          steps={STEPS}
          current={step}
          skipped={skipped}
        />
        {body}
        {error ? (
          <Note tone="danger" id="fts-error">
            {error}
          </Note>
        ) : null}
      </div>
    </div>
  )
}

function StepForm({
  dirty,
  title,
  lead,
  onSubmit,
  children,
}: {
  dirty: boolean
  title: string
  lead: string
  onSubmit?: (event: FormEvent) => void
  children: ReactNode
}) {
  return (
    <form className="tw:flex tw:flex-col tw:gap-4" onSubmit={onSubmit} noValidate>
      <LeaveGuard dirty={dirty} copy={LEAVE_COPY} />
      <div>
        <h1>{title}</h1>
        <p>{lead}</p>
      </div>
      {children}
    </form>
  )
}
