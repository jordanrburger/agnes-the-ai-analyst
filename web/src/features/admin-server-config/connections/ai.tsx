import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useBrand } from '../../../brand'
import type { ConnectionTone } from '../../../patterns/ConnectionCard'
import { settingAnchor } from '../../../patterns/settingsParts'
import { AI_KEY_QUERY_KEY, type ServerConfigApi, type SettingsResponse } from '../api'
import {
  fingerprint,
  Loading,
  text,
  TrackedConnectionCard,
  valueOf,
  type CardOverrides,
  type ConnectionModule,
} from './shared'
import { NamedProviderConnections } from './namedProviders'

export function AiKeyConnection({
  data,
  client,
  overrides,
}: {
  data: SettingsResponse
  client: ServerConfigApi
  overrides?: CardOverrides
}) {
  const brand = useBrand()
  const queryClient = useQueryClient()
  const saved = useQuery({ queryKey: AI_KEY_QUERY_KEY, queryFn: client.aiKeySaved })
  const setting = data.settings.find((s) => s.key === 'ai.api_key')
  const provider = text(valueOf(data, 'ai.provider')) || 'anthropic'
  if (!setting) return null
  if (saved.data === undefined)
    return <Loading failed={saved.isError} what="the AI key" onRetry={() => void saved.refetch()} />
  const usesGoogle = provider === 'vertex'
  const onPage = saved.data
  const fromServer = !!setting.secret_set
  const stored = onPage || fromServer
  let status: { tone: ConnectionTone; text: string }
  if (usesGoogle) status = { tone: 'off', text: 'No key needed' }
  else if (stored) status = { tone: 'off', text: 'Key saved, not tested' }
  else status = { tone: 'bad', text: 'Not set up' }
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['server-config'] })
  const fallback = fromServer
    ? "The key from the server's configuration takes over."
    : 'Summaries, analysis and checks stop working until a new key is added.'
  return (
    <TrackedConnectionCard
      id={settingAnchor('ai.api_key')}
      ready={stored || usesGoogle}
      config={fingerprint(onPage, fromServer, provider, text(valueOf(data, 'ai.model')))}
      title={overrides?.title ?? 'AI key'}
      about={
        overrides?.about ??
        `The key that lets ${brand.full} use the AI company for summaries, analysis and checks. It's billed to your account. Chat has its own key.`
      }
      facts={overrides?.facts}
      actions={overrides?.actions}
      footer={overrides?.footer}
      status={status}
      note={
        usesGoogle ? (
          <p>{brand.full} uses Google Cloud for AI here, so it signs in without a key.</p>
        ) : undefined
      }
      keyField={
        usesGoogle && !stored
          ? undefined
          : {
              label: 'AI key',
              stored,
              placeholder: stored ? 'Paste a new key to replace it' : 'sk-ant-…',
              validate: (v) =>
                provider !== 'anthropic' || v.startsWith('sk-ant-')
                  ? undefined
                  : "That isn't an Anthropic key. Anthropic keys start with sk-ant-.",
              hint:
                fromServer && !onPage
                  ? "The server's configuration has a key. A key saved here is used instead."
                  : undefined,
              onSave: async (value) => {
                await client.setAiKey(value)
                await refresh()
                return 'Saved. Testing it now…'
              },
              onRemove: onPage
                ? async () => {
                    await client.removeAiKey()
                    await refresh()
                    return `Removed. ${fallback}`
                  }
                : undefined,
              removeNote: fallback,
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

export const aiModules: ConnectionModule[] = [
  {
    area: 'ai',
    replaces: [],
    render: ({ data, client }) => (
      <>
        <AiKeyConnection data={data} client={client} />
        <NamedProviderConnections data={data} client={client} />
      </>
    ),
  },
]
