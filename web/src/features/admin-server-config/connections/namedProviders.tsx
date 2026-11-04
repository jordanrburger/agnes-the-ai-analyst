import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { ConnectionTone } from '../../../patterns/ConnectionCard'
import {
  PROVIDER_STATUSES_QUERY_KEY,
  providerKeyQueryKey,
  type ProviderStatus,
  type ServerConfigApi,
  type SettingsResponse,
} from '../api'
import { Loading, text, TrackedConnectionCard, valueOf } from './shared'

const ROUTING_SWITCH = 'features.llm_model_routing_enabled'

interface NamedProvider {
  name: string
  kind: string
  models: string[]
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}

export function namedProviders(data: SettingsResponse): NamedProvider[] {
  if (valueOf(data, ROUTING_SWITCH) !== true) return []
  const section = valueOf(data, 'ai.providers')
  if (!isRecord(section)) return []
  return Object.entries(section)
    .flatMap(([name, block]) =>
      isRecord(block)
        ? [
            {
              name,
              kind: text(block.provider).toLowerCase(),
              models: Array.isArray(block.models) ? block.models.map(text).filter(Boolean) : [],
            },
          ]
        : [],
    )
    .sort((a, b) => a.name.localeCompare(b.name))
}

function NamedProviderConnection({
  provider,
  status,
  client,
}: {
  provider: NamedProvider
  status: ProviderStatus | undefined
  client: ServerConfigApi
}) {
  const { name, kind, models } = provider
  const queryClient = useQueryClient()
  const saved = useQuery({
    queryKey: providerKeyQueryKey(name),
    queryFn: () => client.providerKey(name),
  })
  if (saved.data === undefined)
    return <Loading failed={saved.isError} what={`the key of ${name}`} />
  const stored = saved.data.set
  const keyless = kind === 'vertex'
  const blocked = status?.host_allowed === false
  let state: { tone: ConnectionTone; text: string }
  if (keyless) state = { tone: 'off', text: 'No key needed' }
  else if (!stored) state = { tone: 'bad', text: 'Key missing' }
  else if (blocked) state = { tone: 'bad', text: 'Address not allowed' }
  else state = { tone: 'off', text: 'Key saved' }
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['server-config'] })
  const notes = [
    !keyless && !stored && 'Calls routed to this provider fail until a key is saved.',
    blocked &&
      `The server doesn't allow ${status?.subprocessor || 'its address'}. Whoever runs the server adds it to AGNES_LLM_BASE_URL_HOST_ALLOWLIST.`,
  ].filter(Boolean) as string[]
  const facts = [
    models.length > 0 && { label: 'Models', value: models.join(', ') },
    status?.subprocessor && { label: 'Customer data goes to', value: status.subprocessor },
  ].filter(Boolean) as { label: string; value: string }[]
  const gone = 'Calls routed to this provider fail until a new key is added.'
  return (
    <TrackedConnectionCard
      id={`card-ai-provider-${name}`}
      ready={stored || keyless}
      title={name}
      about={
        keyless
          ? 'Named provider. Calls routed to its models run in the Google Cloud project it names, so it needs no key.'
          : 'Named provider. Calls routed to its models use its own key, never the AI key.'
      }
      status={state}
      note={notes.length ? notes.map((n) => <p key={n}>{n}</p>) : undefined}
      facts={facts}
      keyField={
        keyless && !stored
          ? undefined
          : {
              label: `${name} key`,
              stored,
              hint: 'A new key applies from the next call routed to this provider.',
              onSave: async (value) => {
                await client.setProviderKey(name, value)
                await refresh()
                return 'Saved. Calls routed to this provider use it from their next call.'
              },
              onRemove: stored
                ? async () => {
                    await client.removeProviderKey(name)
                    await refresh()
                    return `Removed. ${gone}`
                  }
                : undefined,
              removeNote: gone,
            }
      }
    />
  )
}

function NamedProviderCards({
  providers,
  client,
}: {
  providers: NamedProvider[]
  client: ServerConfigApi
}) {
  const statuses = useQuery({
    queryKey: PROVIDER_STATUSES_QUERY_KEY,
    queryFn: client.providerStatuses,
    retry: false,
    staleTime: 60_000,
    refetchOnWindowFocus: false,
  })
  return (
    <>
      {providers.map((p) => (
        <NamedProviderConnection
          key={p.name}
          provider={p}
          status={statuses.data?.[p.name]}
          client={client}
        />
      ))}
    </>
  )
}

export function NamedProviderConnections({
  data,
  client,
}: {
  data: SettingsResponse
  client: ServerConfigApi
}) {
  const providers = namedProviders(data)
  if (!providers.length) return null
  return <NamedProviderCards providers={providers} client={client} />
}
