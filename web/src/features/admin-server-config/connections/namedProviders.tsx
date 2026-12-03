import { ButtonInline } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState, type ReactNode } from 'react'
import { ApiError } from '../../../api/errors'
import { useBrand } from '../../../brand'
import type { ConnectionTone } from '../../../patterns/ConnectionCard'
import {
  PROVIDER_STATUSES_QUERY_KEY,
  providerKeyQueryKey,
  type ProviderStatus,
  type ServerConfigApi,
  type SettingsResponse,
} from '../api'
import { Loading, text, TrackedConnectionCard, valueOf, type CardOverrides } from './shared'

const ROUTING_SWITCH = 'features.llm_model_routing_enabled'

const POSTGRES_ONLY =
  'The address check and where customer data goes are available on servers that use the Postgres database.'
const UNCHECKED = "Couldn't check where customer data goes."
const UNCHECKED_ADDRESS =
  "Couldn't check where customer data goes or whether the server allows its address."

const needsPostgres = (err: unknown) => err instanceof ApiError && err.status === 501

export interface NamedProvider {
  name: string
  kind: string
  models: string[]
  keyOptional: boolean
  checkable: boolean
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value)
}

function searchProviderNames(data: SettingsResponse): string[] {
  return ['search.embeddings', 'search.reranker'].flatMap((part) => {
    const name = text(valueOf(data, `${part}.provider`))
    return name && !text(valueOf(data, `${part}.url`)) ? [name] : []
  })
}

export function namedProviders(
  data: SettingsResponse,
  keep: readonly string[] = [],
): NamedProvider[] {
  const routing = valueOf(data, ROUTING_SWITCH) === true
  const listed = [...keep, ...searchProviderNames(data)]
  if (!routing && listed.length === 0) return []
  const section = valueOf(data, 'ai.providers')
  if (!isRecord(section)) return []
  return Object.entries(section)
    .flatMap(([name, block]) => {
      if (!isRecord(block) || !(routing || listed.includes(name))) return []
      const kind = text(block.provider).toLowerCase()
      const models = Array.isArray(block.models) ? block.models.map(text).filter(Boolean) : []
      const keyOptional =
        kind === 'openai_compat' && !models.length && !text(block.anthropic_base_url)
      return [{ name, kind, models, keyOptional, checkable: routing }]
    })
    .sort((a, b) => a.name.localeCompare(b.name))
}

function NamedProviderConnection({
  provider,
  status,
  unchecked,
  client,
  overrides,
}: {
  provider: NamedProvider
  status: ProviderStatus | undefined
  unchecked: ReactNode
  client: ServerConfigApi
  overrides?: CardOverrides
}) {
  const { name, kind, models, keyOptional } = provider
  const brand = useBrand()
  const queryClient = useQueryClient()
  const saved = useQuery({
    queryKey: providerKeyQueryKey(name),
    queryFn: () => client.providerKey(name),
  })
  const stored = saved.data?.set ?? false
  const [held, setHeld] = useState(false)
  useEffect(() => {
    if (stored) setHeld(true)
  }, [stored])
  if (saved.data === undefined)
    return (
      <Loading
        failed={saved.isError}
        what={`the key of ${name}`}
        onRetry={() => void saved.refetch()}
      />
    )
  const keyless = kind === 'vertex'
  if (keyless && !stored && !held && !overrides) return null
  const refused = status?.host_allowed === false
  let state: { tone: ConnectionTone; text: string }
  if (keyless) state = { tone: 'off', text: 'No key needed' }
  else if (!stored && !keyOptional) state = { tone: 'bad', text: 'Not set up' }
  else if (refused) state = { tone: 'bad', text: 'Address refused' }
  else if (!stored) state = { tone: 'off', text: 'No key saved' }
  else state = { tone: 'off', text: 'Key saved, not tested' }
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['server-config'] })
  const notes = [
    keyless &&
      stored &&
      `${brand.full} signs in to Google Cloud for this provider, so this saved key is never used.`,
    !keyless &&
      !keyOptional &&
      !stored &&
      'Calls routed to this provider fail until a key is saved.',
    refused &&
      `The server refuses ${status?.subprocessor || 'its address'}, so ${keyOptional ? 'search can’t use it' : 'calls routed to this provider fail'}. Whoever runs the server adds it to AGNES_LLM_BASE_URL_HOST_ALLOWLIST.`,
  ].filter(Boolean) as string[]
  const lines: ReactNode[] = notes.map((n) => <p key={n}>{n}</p>)
  if (unchecked)
    lines.push(
      <p key="unchecked" className="settings__hint">
        {unchecked}
      </p>,
    )
  const facts = [
    ...(overrides?.facts ??
      (models.length > 0 ? [{ label: 'Models', value: models.join(', ') }] : [])),
    ...(status?.subprocessor
      ? [{ label: 'Customer data goes to', value: status.subprocessor }]
      : []),
  ]
  let loss = 'Calls routed to this provider fail until a new key is added.'
  if (keyless) loss = 'Calls routed to this provider are not affected: it signs in to Google Cloud.'
  if (keyOptional) loss = 'Search then calls this provider without a key.'
  return (
    <TrackedConnectionCard
      id={`card-ai-provider-${name}`}
      ready={stored || keyless || keyOptional}
      title={overrides?.title ?? name}
      about={
        overrides?.about ??
        (keyless
          ? 'Named provider. Calls routed to its models run in the Google Cloud project it names, so it needs no key.'
          : keyOptional
            ? 'Named provider with no models, such as a search model server. Search sends it this key when one is saved.'
            : 'Named provider. Calls routed to its models use its own key, never the AI key.')
      }
      actions={overrides?.actions}
      footer={overrides?.footer}
      status={state}
      statusNote={state.text === 'Key saved, not tested' ? "can't be tested from here" : undefined}
      note={lines.length ? lines : undefined}
      facts={facts}
      keyField={
        keyless && !stored
          ? undefined
          : {
              label: `${name} key`,
              stored,
              hint: keyless
                ? undefined
                : keyOptional
                  ? 'A new key applies from the next search call.'
                  : 'A new key applies from the next call routed to this provider.',
              onSave: async (value) => {
                await client.setProviderKey(name, value)
                await refresh()
                return keyOptional
                  ? 'Saved. Search uses it from its next call.'
                  : 'Saved. Calls routed to this provider use it from their next call.'
              },
              onRemove: stored
                ? async () => {
                    await client.removeProviderKey(name)
                    await refresh()
                    return `Removed. ${loss}`
                  }
                : undefined,
              removeNote: loss,
            }
      }
    />
  )
}

export function NamedProviderCards({
  providers,
  client,
  overrides,
}: {
  providers: NamedProvider[]
  client: ServerConfigApi
  overrides?: (provider: NamedProvider) => CardOverrides
}) {
  const statuses = useQuery({
    queryKey: PROVIDER_STATUSES_QUERY_KEY,
    queryFn: client.providerStatuses,
    enabled: providers.some((p) => p.checkable),
    retry: false,
    staleTime: 60_000,
    refetchOnWindowFocus: false,
  })
  const [retrying, setRetrying] = useState(false)
  const retry = () => {
    setRetrying(true)
    void statuses.refetch().finally(() => setRetrying(false))
  }
  const unchecked = (p: NamedProvider): ReactNode => {
    if (!p.checkable || statuses.data?.[p.name]) return undefined
    if (statuses.isPending && !retrying) return undefined
    if (statuses.isError && needsPostgres(statuses.error)) return POSTGRES_ONLY
    return (
      <>
        {p.kind === 'openai_compat' ? UNCHECKED_ADDRESS : UNCHECKED}{' '}
        <ButtonInline disabled={retrying} onClick={retry}>
          {retrying ? 'Checking…' : 'Try again'}
        </ButtonInline>
      </>
    )
  }
  return (
    <>
      {providers.map((p) => (
        <NamedProviderConnection
          key={p.name}
          provider={p}
          status={statuses.data?.[p.name]}
          unchecked={unchecked(p)}
          client={client}
          overrides={overrides?.(p)}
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
