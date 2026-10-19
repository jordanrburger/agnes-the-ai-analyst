import { Button } from '@keboola/design'
import { useState, type FormEvent, type ReactNode } from 'react'
import { AppLink, Note, PanelStepsIndicator } from '../../patterns'
import { ConfirmationRequired, type FirstTimeSetupApi, type SourceSettings } from './api'
import {
  AdminStep,
  checkAdmin,
  checkSource,
  DataSourceStep,
  DEFAULT_SOURCE,
  type AdminFields,
} from './steps'

const STEPS = ['Admin account', 'Data source', 'Tables', 'First sync'] as const
const ADMIN = 0
const SOURCE = 1
const TABLES = 2
const SYNC = 3

interface Props {
  brand: string
  client: FirstTimeSetupApi
}

/**
 * The setup wizard of an empty instance.
 *
 * - The admin's bearer token lives in state only; the browser gets no session.
 * - The last step sends the admin to /login to sign in with the new account.
 */
export function FirstTimeSetupWizard({ brand, client }: Props) {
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
    body = (
      <StepForm title="Discover Tables" lead="Find and register tables from your data source.">
        {verified ? <Note tone="neutral">Connection verified!</Note> : null}
        <Note tone="neutral">
          Register tables in Admin → Tables once you're signed in to {brand}.
        </Note>
        <div className="tw:flex tw:gap-2">
          <Button type="button" onClick={() => go(SYNC)}>
            Continue
          </Button>
        </div>
      </StepForm>
    )
  } else {
    body = (
      <StepForm title="Almost Done" lead={`Start syncing data and open ${brand}.`}>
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
  title,
  lead,
  onSubmit,
  children,
}: {
  title: string
  lead: string
  onSubmit?: (event: FormEvent) => void
  children: ReactNode
}) {
  return (
    <form className="tw:flex tw:flex-col tw:gap-4" onSubmit={onSubmit} noValidate>
      <div>
        <h1>{title}</h1>
        <p>{lead}</p>
      </div>
      {children}
    </form>
  )
}
