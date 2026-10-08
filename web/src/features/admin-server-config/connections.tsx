// Connections rebuilt on the new page (chat key, data source keys). The rest still open the
// classic page through ClassicConnections until they are rebuilt too.

import { useQuery, useQueryClient } from '@tanstack/react-query'
import { SectionCard } from '../../patterns/SectionCard'
import { ConnectionCard, type ConnectionTone } from '../../patterns/ConnectionCard'
import { SettingsConfirmationRequired, settingAnchor } from '../../patterns/settingsParts'
import {
  CHAT_READINESS_QUERY_KEY,
  DATASOURCE_SECRETS_QUERY_KEY,
  OVERVIEW_QUERY_KEY,
  type DatasourceSecrets,
  type ServerConfigApi,
  type SettingsResponse,
} from './api'
import { ClassicConnections } from './model'

/** Card ids the new page now renders itself, so the classic links for them are dropped. */
export const NATIVE_CARDS = ['chat-section', 'cfg-s-data_source']

const valueOf = (data: SettingsResponse, key: string): unknown =>
  data.settings.find((s) => s.key === key)?.value ?? null

const text = (v: unknown) => (typeof v === 'string' ? v.trim() : '')

/** Plain names for the other things chat needs, as readiness reports them. */
const CHAT_NEEDS: Record<string, string> = {
  anthropic_api_key: 'the chat key',
  jwt_secret_key: 'a sign-in secret on the server (JWT_SECRET_KEY)',
  kai_host_jwt_secret: 'the chat engine secret on the server (KAI_HOST_JWT_SECRET)',
  apps_runner_token: 'the sandbox runner token on the server (APPS_RUNNER_TOKEN)',
  chat_docker_image: 'the chat sandbox image',
  vertex_project_id: 'the Google Cloud project for chat',
  vertex_region: 'the Google Cloud region for chat',
  google_credentials: 'Google Cloud credentials on the server',
}

/** Why the last chat call failed, by the reason the server classified. */
const CHAT_FAILURE: Record<string, { status: string; text: string }> = {
  auth_invalid: {
    status: 'Key turned down',
    text: 'The AI company turned the key down: it is wrong, expired or lacks permission.',
  },
  credit_exhausted: {
    status: 'Account out of credit',
    text: "The key is fine, but the AI company account has run out of credit. Top it up; the key doesn't need changing.",
  },
  provider_error: {
    status: 'AI service problem',
    text: 'The AI company had an outage or rate-limited chat. It usually clears by itself.',
  },
}

function Loading({ failed, what }: { failed: boolean; what: string }) {
  return failed ? (
    <p className="settings__error" role="alert">
      Couldn't load {what}. Reload the page to try again.
    </p>
  ) : (
    <p className="settings__hint">Loading {what}…</p>
  )
}

function ChatKeyConnection({ client }: { client: ServerConfigApi }) {
  const queryClient = useQueryClient()
  const readiness = useQuery({ queryKey: CHAT_READINESS_QUERY_KEY, queryFn: client.chatReadiness })
  const overview = useQuery({ queryKey: OVERVIEW_QUERY_KEY, queryFn: client.overview })
  const keyPending = !!overview.data?.restart.pending.some((p) => p.key === 'card:chat-section')
  const r = readiness.data
  if (!r) return <Loading failed={readiness.isError} what="the chat key" />
  const key = r.secrets.anthropic_api_key ?? { set: false, required: false }
  const usesGoogle = r.llm_provider === 'vertex'
  // On, and the server says the key isn't required: it signs in another way (Google Cloud or
  // workload identity), so there is nothing to paste.
  const keyless = usesGoogle || (r.enabled && !key.required)
  const otherNeeds = r.missing
    .filter((m) => m !== 'anthropic_api_key')
    .map((m) => CHAT_NEEDS[m] ?? m)
  const failure = r.llm_runtime
    ? (CHAT_FAILURE[r.llm_runtime.reason] ?? CHAT_FAILURE.provider_error)
    : null
  let status: { tone: ConnectionTone; text: string }
  if (r.enabled && r.missing.includes('anthropic_api_key'))
    status = { tone: 'bad', text: "Missing, chat can't answer" }
  else if (r.enabled && otherNeeds.length)
    status = { tone: 'bad', text: 'Chat is missing something' }
  else if (failure)
    status = {
      tone: failure.status === 'AI service problem' ? 'warn' : 'bad',
      text: failure.status,
    }
  else if (keyPending) status = { tone: 'warn', text: 'Saved, applies after restart' }
  else if (keyless) status = { tone: r.enabled ? 'ok' : 'off', text: 'No key needed' }
  else if (key.set) status = { tone: 'off', text: 'Key saved, not tested' }
  else status = { tone: 'off', text: 'Not set up' }
  const notes = [
    keyless &&
      (usesGoogle
        ? "Chat runs through Google Cloud here, so it doesn't need a key of its own."
        : "Chat signs in to the AI company with the server's own identity here, so it needs no key."),
    otherNeeds.length > 0 &&
      `Chat also needs ${otherNeeds.join(', ')}. That is set on the server; ask whoever runs it.`,
    keyPending &&
      'The new key is saved. Chat starts using it after Agnes restarts: use the banner at the top of the page.',
    key.set &&
      !r.enabled &&
      'Next: turn on Web chat in Essentials above and save. Chat starts after Agnes restarts.',
    failure &&
      `${failure.text}${r.llm_runtime?.detail ? ` (${r.llm_runtime.detail})` : ''} If you have just replaced the key, this clears once Agnes restarts and chat uses it.`,
  ].filter(Boolean) as string[]
  return (
    <ConnectionCard
      id="card-chat-section"
      title="Chat key"
      about="Chat uses its own AI key, separate from the main AI key that powers summaries and checks."
      status={status}
      note={notes.length ? notes.map((n) => <p key={n}>{n}</p>) : undefined}
      keyField={
        keyless && !key.set
          ? undefined
          : {
              label: 'Anthropic key for chat',
              stored: key.set,
              placeholder: key.set ? 'Paste a new key to replace it' : 'sk-ant-…',
              hint: 'Chat starts using a new key after Agnes restarts. To remove the key, ask whoever runs the server.',
              onSave: async (value) => {
                await client.saveChatKey(value)
                await queryClient.invalidateQueries({ queryKey: ['server-config'] })
                return 'Saved. Testing it now…'
              },
            }
      }
      test={{
        label: 'Test chat',
        blockedReason: key.set || keyless ? undefined : 'Add a key first.',
        run: client.testChatKey,
      }}
    />
  )
}

/** The main AI key (ai.api_key): saved through the settings, tested with one tiny AI call. */
function AiKeyConnection({ data, client }: { data: SettingsResponse; client: ServerConfigApi }) {
  const queryClient = useQueryClient()
  const setting = data.settings.find((s) => s.key === 'ai.api_key')
  const provider = text(valueOf(data, 'ai.provider')) || 'anthropic'
  if (!setting) return null
  const usesGoogle = provider === 'vertex'
  const stored = !!setting.secret_set
  const fromServer = setting.source === 'env' || setting.locked
  let status: { tone: ConnectionTone; text: string }
  if (usesGoogle) status = { tone: 'off', text: 'No key needed' }
  else if (stored) status = { tone: 'off', text: 'Key saved, not tested' }
  else status = { tone: 'bad', text: 'No key yet' }
  const saveKey = async (value: string | null) => {
    await client.save({ ai: { api_key: value } }, [])
    await queryClient.invalidateQueries({ queryKey: ['server-config'] })
  }
  return (
    <ConnectionCard
      id={settingAnchor('ai.api_key')}
      title="AI key"
      about="The key that lets Agnes use the AI company for summaries, analysis and checks. It's billed to your account. Chat has its own key."
      status={status}
      note={
        usesGoogle ? (
          <p>Agnes uses Google Cloud for AI here, so it signs in without a key.</p>
        ) : undefined
      }
      keyField={
        usesGoogle && !stored
          ? undefined
          : {
              label: 'AI key',
              stored,
              placeholder: stored ? 'Paste a new key to replace it' : 'sk-ant-…',
              lockedReason: fromServer
                ? 'Set on the server. Ask whoever runs it to change it.'
                : undefined,
              onSave: async (value) => {
                await saveKey(value)
                return 'Saved. Testing it now…'
              },
              onRemove: async () => {
                await saveKey(null)
                return 'Removed. AI features stop working until a new key is added, unless the server has one of its own.'
              },
              removeNote:
                'Summaries, analysis and checks stop working until a new key is added, unless the server has one of its own.',
            }
      }
      test={{
        label: 'Test the key',
        blockedReason: stored || usesGoogle ? undefined : 'Add a key first.',
        run: client.testAiKey,
      }}
    />
  )
}

interface SourceSpec {
  id: 'keboola' | 'bigquery'
  title: string
  about: string
  secret: string
  keyLabel: string
  multiline?: boolean
  placeholder?: string
  /** The address-like setting the connection needs, saved from the card. */
  where: { label: string; key: string; path: [string, string]; placeholder: string }
  optionalKey?: string
  validate: (value: string) => string | undefined
}

const SOURCES: SourceSpec[] = [
  {
    id: 'keboola',
    title: 'Keboola',
    about: "Agnes reads your tables from a Keboola project's storage.",
    secret: 'KEBOOLA_STORAGE_TOKEN',
    keyLabel: 'Storage token',
    placeholder: 'Paste a Keboola storage token',
    where: {
      label: 'Keboola address',
      key: 'data_source.keboola.stack_url',
      path: ['keboola', 'stack_url'],
      placeholder: 'https://connection.keboola.com',
    },
    validate: (v) =>
      v.startsWith('{')
        ? 'That looks like a Google key file. It belongs in the BigQuery connection.'
        : undefined,
  },
  {
    id: 'bigquery',
    title: 'BigQuery',
    about: 'Agnes reads your tables from Google BigQuery.',
    secret: 'BIGQUERY_SERVICE_ACCOUNT_JSON',
    keyLabel: 'Service account key',
    multiline: true,
    placeholder: 'Paste the JSON key file from Google Cloud',
    where: {
      label: 'Google Cloud project',
      key: 'data_source.bigquery.project',
      path: ['bigquery', 'project'],
      placeholder: 'my-project-id',
    },
    optionalKey:
      'The key is optional. Without one, Agnes signs in with the Google identity of the server it runs on.',
    validate: (v) => {
      try {
        const parsed = JSON.parse(v) as { type?: unknown }
        return parsed && parsed.type === 'service_account'
          ? undefined
          : "That isn't a service account key. Paste the whole JSON file you downloaded from Google Cloud."
      } catch {
        return "That isn't a JSON key file. Paste the whole file you downloaded from Google Cloud."
      }
    },
  },
]

function SourceConnection({
  spec,
  data,
  secrets,
  client,
  main,
}: {
  spec: SourceSpec
  data: SettingsResponse
  secrets: DatasourceSecrets
  client: ServerConfigApi
  main: boolean
}) {
  const queryClient = useQueryClient()
  const secret = secrets.secrets.find((s) => s.name === spec.secret)
  const stored = !!secret?.has_value
  const address = text(valueOf(data, spec.where.key))
  // Keboola can read its token from another server variable named in the settings.
  const tokenEnv = spec.id === 'keboola' ? text(valueOf(data, 'data_source.keboola.token_env')) : ''
  const customEnv = !!tokenEnv && tokenEnv !== spec.secret
  const fromServer = secret?.source === 'env' || customEnv
  const hasKey = stored || customEnv || !!spec.optionalKey
  // Only a passing test may say "working"; filled-in fields only say "not tested".
  let status: { tone: ConnectionTone; text: string }
  if (!address) status = { tone: main ? 'warn' : 'off', text: `${spec.where.label} missing` }
  else if (!hasKey) status = { tone: main ? 'warn' : 'off', text: 'Key missing' }
  else status = { tone: 'off', text: stored ? 'Key saved, not tested' : 'Not tested' }
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['server-config'] })
  const nextStep = () => (address ? 'Testing it now…' : `Add the ${spec.where.label} to test it.`)
  return (
    <ConnectionCard
      id={`card-source-${spec.id}`}
      title={main ? `${spec.title} (main data source)` : spec.title}
      about={
        main ? spec.about : `${spec.about} Not your main data source, but tables can still use it.`
      }
      status={status}
      defaultOpen={main && status.tone !== 'ok'}
      note={spec.optionalKey ? <p>{spec.optionalKey}</p> : undefined}
      fields={[
        {
          label: spec.where.label,
          value: address,
          placeholder: spec.where.placeholder,
          hint: 'Syncing uses a new value after Agnes restarts. The test uses it right away.',
          onSave: async (value) => {
            try {
              await client.save(
                { data_source: { [spec.where.path[0]]: { [spec.where.path[1]]: value } } },
                [],
              )
            } catch (err) {
              const said = err instanceof Error ? err.message : ''
              if (/resolve hostname|not reachable|invalid url|must be https/i.test(said))
                throw new Error(
                  `Agnes couldn't use that address. Check the spelling, e.g. ${spec.where.placeholder}.`,
                  { cause: err },
                )
              if (err instanceof SettingsConfirmationRequired)
                throw new Error(
                  `${err.body} Change it under Advanced settings below, where you can confirm.`,
                  { cause: err },
                )
              throw err
            }
            await refresh()
            return 'Saved.'
          },
        },
      ]}
      keyField={{
        label: spec.keyLabel,
        stored: stored || customEnv,
        validate: spec.validate,
        removeNote: spec.optionalKey
          ? "Agnes goes back to signing in with the server's own Google identity."
          : undefined,
        multiline: spec.multiline,
        placeholder: spec.placeholder,
        lockedReason: fromServer
          ? `Set on the server (${customEnv ? tokenEnv : spec.secret}). Ask whoever runs it to change it.`
          : !secrets.can_store_secrets
            ? "This server can't store keys yet. Ask whoever runs it to set AGNES_VAULT_KEY."
            : undefined,
        onSave: async (value) => {
          await client.setDatasourceSecret(spec.secret, value)
          await refresh()
          return `Saved. ${nextStep()}`
        },
        onRemove: async () => {
          await client.removeDatasourceSecret(spec.secret)
          await refresh()
          return spec.optionalKey
            ? `Removed. Agnes signs in to ${spec.title} with the server's Google identity again.`
            : `Removed. Agnes can't read ${spec.title} until a new key is added.`
        },
      }}
      test={{
        blockedReason: !address
          ? `Add the ${spec.where.label} first.`
          : !hasKey
            ? 'Add the key first.'
            : undefined,
        run: spec.id === 'keboola' ? client.testKeboola : client.testBigQuery,
      }}
    />
  )
}

function DataSourceConnections({
  data,
  client,
}: {
  data: SettingsResponse
  client: ServerConfigApi
}) {
  const secrets = useQuery({
    queryKey: DATASOURCE_SECRETS_QUERY_KEY,
    queryFn: client.datasourceSecrets,
  })
  if (!secrets.data) return <Loading failed={secrets.isError} what="the data source keys" />
  const chosen = text(valueOf(data, 'data_source.type'))
  const main = SOURCES.find((s) => s.id === chosen)
  // Both sources always show, the main one first, so either can be set up before switching.
  const ordered = main ? [main, ...SOURCES.filter((s) => s !== main)] : SOURCES
  return (
    // The wrapper keeps the overview's "Connect a data source" link landing here.
    <div id="card-cfg-s-data_source">
      {!main && (
        <p className="settings__hint connection">
          No main data source is chosen yet. Set one up below, then pick it as the main data source
          above.
        </p>
      )}
      {ordered.map((s) => (
        <SourceConnection
          key={s.id}
          spec={s}
          data={data}
          secrets={secrets.data}
          client={client}
          main={s === main}
        />
      ))}
      <p className="settings__hint connection">
        Keys for Snowflake, Databricks and Google Workspace are on the{' '}
        <a href="/admin/datasource-credentials">data source credentials page</a>.
      </p>
    </div>
  )
}

/** The Connections section of an area: rebuilt connections first, then classic-page links. */
export function AreaConnections({
  data,
  area,
  client,
}: {
  data: SettingsResponse
  area: string
  client: ServerConfigApi
}) {
  const native =
    area === 'ai' ? (
      <AiKeyConnection data={data} client={client} />
    ) : area === 'chat' ? (
      <ChatKeyConnection client={client} />
    ) : area === 'data' ? (
      <DataSourceConnections data={data} client={client} />
    ) : null
  const classic = data.cards.some(
    (c) => c.area === area && c.group !== 'Not active' && !NATIVE_CARDS.includes(c.card_id),
  )
  if (!native && !classic) return null
  return (
    <SectionCard id="connections" title="Connections" meta="Other services this area uses">
      {native}
      {classic && <ClassicConnections data={data} area={area} skip={NATIVE_CARDS} />}
    </SectionCard>
  )
}
