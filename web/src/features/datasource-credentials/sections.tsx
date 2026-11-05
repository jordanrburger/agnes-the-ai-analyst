import { AppLink } from '../../patterns/AppLink'
import { Alert, Badge } from '@keboola/design'
import type { DangerAction, FormSection, SecretState } from '../../patterns/FormPage'
import {
  BQ_SERVICE_ACCOUNT,
  connectionFailure,
  GWS_CLIENT_ID,
  GWS_CLIENT_SECRET,
  saveFailure,
  type DatasourceCredentialsApi,
  type SecretsStatus,
  type SecretStatus,
} from './api'

type Source = SecretStatus['source']

const GWS_LABEL = 'Drive, Gmail and Calendar credentials'

const CLIENT_ID_EXAMPLE = '123456789-abcdef.apps.googleusercontent.com'

const GWS_SAVE_ERRORS: Record<string, string> = {
  invalid_gws_client_id: `Invalid Client ID format — expected e.g. ${CLIENT_ID_EXAMPLE}`,
}

const BQ_SAVE_ERRORS: Record<string, string> = {
  invalid_service_account_json:
    'Invalid service account JSON — must include type, private_key, client_email and be under 64 KiB.',
}

const SOURCE_BADGE: Record<
  Exclude<Source, 'unset'>,
  { label: string; color: 'green-inverse' | 'blue-inverse' }
> = {
  env: { label: 'env', color: 'blue-inverse' },
  vault: { label: 'vault', color: 'green-inverse' },
}

export interface SectionDeps {
  client: DatasourceCredentialsApi
  brand: string
  writable: boolean
  refresh: () => Promise<void>
  saved: (message: string) => Promise<void>
}

function sourceOf(status: SecretsStatus, name: string): Source {
  return status.secrets.find((s) => s.name === name)?.source ?? 'unset'
}

function combinedSource(sources: Source[]): Source {
  if (sources.includes('env')) return 'env'
  if (sources.includes('vault')) return 'vault'
  return 'unset'
}

function secretState(source: Source): SecretState {
  if (source === 'env') return 'pinned'
  return source === 'vault' ? 'set' : 'unset'
}

function SourceBadge({ source }: { source: Source }) {
  if (source === 'unset')
    return (
      <span className="tw:text-muted-foreground" data-source={source}>
        unset
      </span>
    )
  const { label, color } = SOURCE_BADGE[source]
  return (
    <Badge variant="pill" color={color} data-source={source}>
      {label}
    </Badge>
  )
}

function storedAs(name: string) {
  return (
    <>
      Stored as <code>{name}</code>. Write-only — never echoed back.
    </>
  )
}

function pinnedBy(name: string) {
  return (
    <>
      Set by the <code>{name}</code> environment variable on the server, which always takes
      precedence.
    </>
  )
}

function GwsIntro({ brand }: { brand: string }) {
  return (
    <>
      <p>
        These credentials are used by <b>analysts in Claude Code</b>, not by the server —{' '}
        <code>agnes init</code> writes them into the analyst&apos;s workspace, and each analyst then
        signs in to their own Drive, Gmail and Calendar. Nothing here is extracted onto this
        instance, so the connector produces no tables in{' '}
        <AppLink href="/admin/data-sources">Data sources</AppLink>.
      </p>
      <p>
        This is <b>not</b> Workspace sign-in. Sign-in uses a separate OAuth client, set by the{' '}
        <code>GOOGLE_CLIENT_ID</code> / <code>GOOGLE_CLIENT_SECRET</code> environment variables; who
        may log in is <code>auth.allowed_domain</code> in <code>instance.yaml</code>.
      </p>
      <Alert
        mode="collapsible"
        variant="info"
        title="How to get these credentials"
        defaultOpen={false}
      >
        <ol>
          <li>
            <strong>Pick or create a GCP project</strong>
            <br />
            <AppLink
              href="https://console.cloud.google.com/projectselector2/home"
              target="_blank"
              rel="noopener noreferrer"
            >
              Open GCP project selector →
            </AppLink>
          </li>
          <li>
            <strong>Configure the OAuth consent screen</strong>
            <br />
            User type: <em>Internal</em>. App name: <em>{brand}</em>. Support email: your admin
            email.
            <br />
            <AppLink
              href="https://console.cloud.google.com/apis/credentials/consent"
              target="_blank"
              rel="noopener noreferrer"
            >
              Open OAuth consent screen →
            </AppLink>
          </li>
          <li>
            <strong>Enable the required APIs</strong> (one click):
            <br />
            <AppLink
              href="https://console.cloud.google.com/apis/enableflow?apiid=drive.googleapis.com,gmail.googleapis.com,calendar-json.googleapis.com,chat.googleapis.com"
              target="_blank"
              rel="noopener noreferrer"
            >
              Enable Drive, Gmail, Calendar, Chat APIs →
            </AppLink>
          </li>
          <li>
            <strong>Create an OAuth client</strong>
            <br />
            Type: <em>Desktop app</em>. Name: <em>{brand}</em>.
            <br />
            <AppLink
              href="https://console.cloud.google.com/apis/credentials/oauthclient"
              target="_blank"
              rel="noopener noreferrer"
            >
              Open Credentials → Create OAuth client →
            </AppLink>
          </li>
          <li>
            <strong>Copy the credentials</strong>
            <br />
            Click the client you just created → copy <em>Client ID</em> and <em>Client Secret</em>{' '}
            into the fields below.
          </li>
        </ol>
      </Alert>
    </>
  )
}

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim() : ''
}

interface PendingSecret {
  name: string
  label: string
  value: string
}

async function storeAll(
  deps: SectionDeps,
  pending: PendingSecret[],
  errors: Record<string, string>,
): Promise<void> {
  const stored: string[] = []
  for (const { name, label, value } of pending) {
    try {
      await deps.client.store(name, value)
      stored.push(label)
    } catch (error) {
      const failure = saveFailure(error, errors)
      if (stored.length === 0) throw new Error(failure, { cause: error })
      await deps.refresh()
      throw new Error(`${stored.join(' and ')} saved, but ${label} was not: ${failure}`, {
        cause: error,
      })
    }
  }
}

export function gwsSection(status: SecretsStatus, deps: SectionDeps): FormSection {
  const idSource = sourceOf(status, GWS_CLIENT_ID)
  const secretSource = sourceOf(status, GWS_CLIENT_SECRET)
  return {
    id: 'gws',
    title: 'Google Drive, Gmail & Calendar',
    description: 'OAuth client for the analyst-side Workspace connector',
    badges: <SourceBadge source={combinedSource([idSource, secretSource])} />,
    intro: <GwsIntro brand={deps.brand} />,
    fields: [
      {
        kind: 'secret',
        name: 'clientId',
        label: 'Client ID',
        input: 'text',
        state: secretState(idSource),
        placeholder: '123456789012-abcdefg.apps.googleusercontent.com',
        help: storedAs(GWS_CLIENT_ID),
        pinned: pinnedBy(GWS_CLIENT_ID),
      },
      {
        kind: 'secret',
        name: 'clientSecret',
        label: 'Client Secret',
        state: secretState(secretSource),
        placeholder: 'GOCSPX-…',
        help: storedAs(GWS_CLIENT_SECRET),
        pinned: pinnedBy(GWS_CLIENT_SECRET),
      },
    ],
    values: {},
    submitDisabled: !deps.writable,
    test: {
      label: 'Test',
      run: async (values) => {
        const clientId = text(values.clientId)
        if (!clientId) return { ok: false, message: 'Enter a Client ID to test' }
        return (await deps.client.validateGwsClientId(clientId))
          ? { ok: true, message: 'Valid Client ID format' }
          : { ok: false, message: `Invalid format — expected e.g. ${CLIENT_ID_EXAMPLE}` }
      },
    },
    onSubmit: async (values) => {
      const pending: PendingSecret[] = []
      if (text(values.clientId)) {
        pending.push({ name: GWS_CLIENT_ID, label: 'Client ID', value: text(values.clientId) })
      }
      if (text(values.clientSecret)) {
        pending.push({
          name: GWS_CLIENT_SECRET,
          label: 'Client Secret',
          value: text(values.clientSecret),
        })
      }
      if (pending.length === 0) throw new Error('Enter Client ID and/or Client Secret.')
      await storeAll(deps, pending, GWS_SAVE_ERRORS)
      await deps.saved(`${GWS_LABEL} saved.`)
    },
  }
}

export function bigQuerySection(status: SecretsStatus, deps: SectionDeps): FormSection {
  const source = sourceOf(status, BQ_SERVICE_ACCOUNT)
  return {
    id: 'bigquery',
    title: 'BigQuery',
    description: 'Service account JSON for remote queries and materialisation',
    badges: <SourceBadge source={source} />,
    fields: [
      {
        kind: 'readonly',
        name: 'project',
        label: 'Project / billing / location',
        value: (
          <>
            Read-only — configure via{' '}
            <AppLink href="/admin/server-config">Instance settings</AppLink> (data_source →
            bigquery).
          </>
        ),
      },
      {
        kind: 'secret',
        name: 'serviceAccount',
        label: 'Service account key JSON',
        input: 'multiline',
        state: secretState(source),
        placeholder:
          '{"type": "service_account", "project_id": "...", "private_key": "...", "client_email": "..."}',
        help: (
          <>
            Stored as <code>{BQ_SERVICE_ACCOUNT}</code>. Validated (type, private_key, client_email
            required), size-capped at 64 KiB, cleared from the form after saving. Never written to
            disk — kept in memory only.
          </>
        ),
        pinned: pinnedBy(BQ_SERVICE_ACCOUNT),
      },
    ],
    values: {},
    submitDisabled: !deps.writable,
    test: {
      label: 'Test connection',
      run: async () => {
        try {
          const result = await deps.client.testBigQuery()
          return {
            ok: true,
            message: `Connected — ${result.billing_project} (${result.elapsed_ms} ms)`,
          }
        } catch (error) {
          return { ok: false, message: connectionFailure(error) }
        }
      },
    },
    onSubmit: async (values) => {
      const json = text(values.serviceAccount)
      if (!json) throw new Error('Paste the service account JSON first.')
      await storeAll(
        deps,
        [{ name: BQ_SERVICE_ACCOUNT, label: 'Service account', value: json }],
        BQ_SAVE_ERRORS,
      )
      await deps.saved('BigQuery service account saved.')
    },
  }
}

export function clearActions(status: SecretsStatus, deps: SectionDeps): DangerAction[] {
  const actions: DangerAction[] = []
  const gwsInVault = [GWS_CLIENT_ID, GWS_CLIENT_SECRET].filter(
    (name) => sourceOf(status, name) === 'vault',
  )
  if (gwsInVault.length > 0) {
    actions.push({
      id: 'clear-gws',
      title: `Clear ${GWS_LABEL.toLowerCase()}`,
      description: 'Removes the stored Client ID and Client Secret from the vault.',
      actionLabel: 'Clear',
      confirmTitle: `Clear ${GWS_LABEL}?`,
      confirmBody:
        'They will be removed from the vault. The environment variables (if set) will still be used.',
      confirmLabel: 'Clear',
      busyLabel: 'Clearing…',
      resetSections: ['gws'],
      onConfirm: async () => {
        await Promise.all(gwsInVault.map((name) => deps.client.clear(name)))
        await deps.saved(`${GWS_LABEL} cleared.`)
      },
    })
  }
  if (sourceOf(status, BQ_SERVICE_ACCOUNT) === 'vault') {
    actions.push({
      id: 'clear-bigquery',
      title: 'Clear BigQuery service account',
      description: 'Removes the stored service account key from the vault.',
      actionLabel: 'Clear',
      confirmTitle: 'Clear BigQuery service account?',
      confirmBody:
        'It will be removed from the vault. The environment variable (if set) will still be used.',
      confirmLabel: 'Clear',
      busyLabel: 'Clearing…',
      resetSections: ['bigquery'],
      onConfirm: async () => {
        await deps.client.clear(BQ_SERVICE_ACCOUNT)
        await deps.saved('BigQuery service account cleared.')
      },
    })
  }
  return actions
}
