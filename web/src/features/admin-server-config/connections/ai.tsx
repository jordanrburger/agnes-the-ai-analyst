import { useQueryClient } from '@tanstack/react-query'
import type { ConnectionTone } from '../../../patterns/ConnectionCard'
import { settingAnchor } from '../../../patterns/settingsParts'
import type { ServerConfigApi, SettingsResponse } from '../api'
import { fingerprint, text, TrackedConnectionCard, valueOf, type ConnectionModule } from './shared'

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
  else status = { tone: 'bad', text: 'Not set up' }
  const saveKey = async (value: string | null) => {
    if (value) {
      const reference = await client.setAiKey(value)
      await client.save({ ai: { api_key: reference } }, [])
    } else {
      await client.removeAiKey()
      await client.save({ ai: { api_key: null } }, [])
    }
    await queryClient.invalidateQueries({ queryKey: ['server-config'] })
  }
  return (
    <TrackedConnectionCard
      id={settingAnchor('ai.api_key')}
      ready={stored || usesGoogle}
      config={fingerprint(stored, provider, text(valueOf(data, 'ai.model')))}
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
              validate: (v) =>
                provider !== 'anthropic' || v.startsWith('sk-ant-')
                  ? undefined
                  : "That isn't an Anthropic key. Anthropic keys start with sk-ant-.",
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

export const aiModules: ConnectionModule[] = [
  {
    area: 'ai',
    replaces: [],
    render: ({ data, client }) => <AiKeyConnection data={data} client={client} />,
  },
]
