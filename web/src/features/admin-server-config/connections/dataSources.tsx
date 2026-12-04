import { AppLink } from '../../../patterns/AppLink'
import { useBrand } from '../../../brand'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { ConnectionTone } from '../../../patterns/ConnectionCard'
import { SettingsConfirmationRequired } from '../../../patterns/settingsParts'
import {
  DATASOURCE_SECRETS_QUERY_KEY,
  SOURCE_CONNECTIONS_QUERY_KEY,
  type DatasourceSecrets,
  type ServerConfigApi,
  type SettingsResponse,
  type SourceConnection,
} from '../api'
import { Loading, text, TrackedConnectionCard, valueOf, type ConnectionModule } from './shared'

interface SourceSpec {
  id: 'keboola' | 'bigquery'
  title: string
  about: string
  secret: string
  keyLabel: string
  multiline?: boolean
  placeholder?: string
  where: { label: string; key: string; path: [string, string]; placeholder: string }
  optionalKey?: string
  validate: (value: string) => string | undefined
}

const sourceSpecs = (brandName: string): SourceSpec[] => [
  {
    id: 'keboola',
    title: 'Keboola',
    about: `${brandName} reads your tables from a Keboola project's storage.`,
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
    about: `${brandName} reads your tables from Google BigQuery.`,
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
    optionalKey: `The key is optional. Without one, ${brandName} signs in with the Google identity of the server it runs on.`,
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
  const brand = useBrand()
  const queryClient = useQueryClient()
  const secret = secrets.secrets.find((s) => s.name === spec.secret)
  const stored = !!secret?.has_value
  const address = text(valueOf(data, spec.where.key))
  const tokenEnv = spec.id === 'keboola' ? text(valueOf(data, 'data_source.keboola.token_env')) : ''
  const customEnv = !!tokenEnv && tokenEnv !== spec.secret
  const fromServer = secret?.source === 'env' || customEnv
  const hasKey = stored || customEnv || !!spec.optionalKey
  let status: { tone: ConnectionTone; text: string }
  if (!address) status = { tone: main ? 'warn' : 'off', text: `${spec.where.label} missing` }
  else if (!hasKey) status = { tone: main ? 'warn' : 'off', text: 'Key missing' }
  else status = { tone: 'off', text: stored ? 'Key saved, not tested' : 'Not tested' }
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['server-config'] })
  const nextStep = () => (address ? 'Testing it now…' : `Add the ${spec.where.label} to test it.`)
  return (
    <TrackedConnectionCard
      id={`card-source-${spec.id}`}
      adminKeys
      ready={!!address && hasKey}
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
          hint: `Syncing uses a new value after ${brand.full} restarts. The test uses it right away.`,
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
                  `${brand.full} couldn't use that address. Check the spelling, e.g. ${spec.where.placeholder}.`,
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
            return `${spec.where.label} saved.`
          },
        },
      ]}
      keyField={{
        label: spec.keyLabel,
        stored: stored || customEnv,
        validate: spec.validate,
        removeNote: spec.optionalKey
          ? `${brand.full} goes back to signing in with the server's own Google identity.`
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
            ? `Removed. ${brand.full} signs in to ${spec.title} with the server's Google identity again.`
            : `Removed. ${brand.full} can't read ${spec.title} until a new key is added.`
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

function ManagedSourceConnection({
  spec,
  connections,
  client,
  main,
}: {
  spec: SourceSpec
  connections: SourceConnection[]
  client: ServerConfigApi
  main: boolean
}) {
  const primary = connections.find((c) => c.is_default) ?? connections[0]
  const addressOf = (c: SourceConnection) =>
    text(c.config?.[spec.where.path[1]] as never) || 'No address'
  const keyOf = (c: SourceConnection) =>
    c.has_secret || c.token_env
      ? 'key set'
      : spec.optionalKey
        ? "server's Google identity"
        : 'no key'
  return (
    <TrackedConnectionCard
      id={`card-source-${spec.id}`}
      ready
      config={JSON.stringify(
        connections.map((c) => [c.id, addressOf(c), keyOf(c), !!c.is_default]),
      )}
      title={main ? `${spec.title} (main data source)` : spec.title}
      about={spec.about}
      status={{ tone: 'off', text: 'Not tested' }}
      facts={connections.map((c) => ({
        label: connections.length > 1 && c === primary ? `${c.name} (used by default)` : c.name,
        value: `${addressOf(c)} · ${keyOf(c)}`,
      }))}
      note={
        <p>
          Change the {spec.where.label.toLowerCase()} or key, or add another {spec.title}{' '}
          connection, on the <AppLink href="/admin/data-sources">Data sources page</AppLink>.
        </p>
      }
      test={{
        label: connections.length > 1 ? 'Test the default connection' : undefined,
        run:
          spec.id === 'keboola' && primary
            ? () => client.testSourceConnection(primary.id, spec.title)
            : client.testBigQuery,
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
  const brand = useBrand()
  const secrets = useQuery({
    queryKey: DATASOURCE_SECRETS_QUERY_KEY,
    queryFn: client.datasourceSecrets,
  })
  const connections = useQuery({
    queryKey: SOURCE_CONNECTIONS_QUERY_KEY,
    queryFn: client.sourceConnections,
  })
  if (!secrets.data)
    return (
      <Loading
        failed={secrets.isError}
        what="the data source keys"
        onRetry={() => void secrets.refetch()}
      />
    )
  if (!connections.data)
    return (
      <Loading
        failed={connections.isError}
        what="the data source connections"
        onRetry={() => void connections.refetch()}
      />
    )
  const chosen = text(valueOf(data, 'data_source.type'))
  const specs = sourceSpecs(brand.full)
  const main = specs.find((s) => s.id === chosen)
  const ordered = main ? [main, ...specs.filter((s) => s !== main)] : specs
  return (
    <div id="card-cfg-s-data_source">
      {!main && (
        <p className="settings__hint connection">
          No main data source is chosen yet. Set one up below, then pick it as the main data source
          above.
        </p>
      )}
      {ordered.map((s) => {
        const rows = connections.data.filter((c) => c.source_type === s.id)
        return rows.length ? (
          <ManagedSourceConnection
            key={s.id}
            spec={s}
            connections={rows}
            client={client}
            main={s === main}
          />
        ) : (
          <SourceConnection
            key={s.id}
            spec={s}
            data={data}
            secrets={secrets.data}
            client={client}
            main={s === main}
          />
        )
      })}
      <p className="settings__hint connection">
        Keys for Snowflake, Databricks and Google Workspace are on the{' '}
        <AppLink href="/admin/datasource-credentials">data source credentials page</AppLink>.
      </p>
    </div>
  )
}

export const dataSourceModules: ConnectionModule[] = [
  {
    area: 'data',
    replaces: ['cfg-s-data_source'],
    render: ({ data, client }) => <DataSourceConnections data={data} client={client} />,
  },
]
