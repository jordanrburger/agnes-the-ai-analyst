import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { ConnectionTone } from '../../../patterns/ConnectionCard'
import { CHAT_READINESS_QUERY_KEY, OVERVIEW_QUERY_KEY, type ServerConfigApi } from '../api'
import { fingerprint, Loading, TrackedConnectionCard, type ConnectionModule } from './shared'

const CHAT_NEEDS: Record<string, string> = {
  anthropic_api_key: 'the chat key',
  jwt_secret_key: 'a sign-in secret on the server (JWT_SECRET_KEY)',
  kai_host_jwt_secret: 'the chat engine secret on the server (KAI_HOST_JWT_SECRET)',
  apps_runner_token: 'the sandbox runner token on the server (APPS_RUNNER_TOKEN)',
  chat_docker_image: 'the chat sandbox image',
  vertex_project_id: 'the Google Cloud project for chat',
  vertex_region: 'the Google Cloud region for chat',
  google_credentials: 'Google Cloud credentials on the server',
  chat_llm_gateway_switch: 'the chat_llm_gateway switch turned on',
  chat_gateway_base_url:
    'the LLM gateway address (chat.llm.gateway.base_url), with its host on the allowlist',
  chat_gateway_api_key: 'the LLM gateway key (agnes admin ai-key set --chat-gateway)',
}

const GATEWAY_NEEDS = new Set([
  'chat_llm_gateway_switch',
  'chat_gateway_base_url',
  'chat_gateway_api_key',
])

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

function ChatKeyConnection({ client }: { client: ServerConfigApi }) {
  const queryClient = useQueryClient()
  const readiness = useQuery({ queryKey: CHAT_READINESS_QUERY_KEY, queryFn: client.chatReadiness })
  const overview = useQuery({ queryKey: OVERVIEW_QUERY_KEY, queryFn: client.overview })
  const keyPending = !!overview.data?.restart.pending.some((p) => p.key === 'card:chat-section')
  const r = readiness.data
  if (!r)
    return (
      <Loading
        failed={readiness.isError}
        what="the chat key"
        onRetry={() => void readiness.refetch()}
      />
    )
  const key = r.secrets.anthropic_api_key ?? { set: false, required: false }
  const pendingChange = !keyPending
    ? null
    : !key.set
      ? 'removed'
      : r.anthropic_api_key_source === 'server'
        ? 'server'
        : 'saved'
  const usesGoogle = r.llm_provider === 'vertex'
  const usesGateway = r.llm_provider === 'gateway'
  const keyless = usesGoogle || usesGateway || (r.enabled && !key.required)
  const otherNeeds = r.missing
    .filter((m) => m !== 'anthropic_api_key' && !GATEWAY_NEEDS.has(m))
    .map((m) => CHAT_NEEDS[m] ?? m)
  const gatewayNeeds = r.missing.filter((m) => GATEWAY_NEEDS.has(m)).map((m) => CHAT_NEEDS[m] ?? m)
  const failure = r.llm_runtime
    ? (CHAT_FAILURE[r.llm_runtime.reason] ?? CHAT_FAILURE.provider_error)
    : null
  let status: { tone: ConnectionTone; text: string }
  if (r.enabled && r.missing.includes('anthropic_api_key'))
    status = { tone: 'bad', text: "Missing, chat can't answer" }
  else if (r.enabled && (otherNeeds.length || gatewayNeeds.length))
    status = { tone: 'bad', text: 'Chat is missing something' }
  else if (failure)
    status = {
      tone: failure.status === 'AI service problem' ? 'warn' : 'bad',
      text: failure.status,
    }
  else if (pendingChange)
    status = {
      tone: 'warn',
      text:
        pendingChange === 'saved'
          ? 'Saved, applies after restart'
          : 'Removed, applies after restart',
    }
  else if (usesGateway) status = { tone: r.enabled ? 'ok' : 'off', text: 'Uses your LLM gateway' }
  else if (keyless) status = { tone: r.enabled ? 'ok' : 'off', text: 'No key needed' }
  else if (key.set) status = { tone: 'off', text: 'Key saved, not tested' }
  else status = { tone: 'off', text: 'Not set up' }
  const notes = [
    keyless &&
      (usesGoogle
        ? "Chat runs through Google Cloud here, so it doesn't need a key of its own."
        : usesGateway
          ? "Chat runs through your LLM gateway here, with the gateway's own key, so it doesn't use an Anthropic key."
          : "Chat signs in to the AI company with the server's own identity here, so it needs no key."),
    gatewayNeeds.length > 0 && `Chat on the LLM gateway also needs ${gatewayNeeds.join(', ')}.`,
    otherNeeds.length > 0 &&
      `Chat also needs ${otherNeeds.join(', ')}. That is set on the server; ask whoever runs it.`,
    pendingChange === 'saved' &&
      'The new key is saved. Chat starts using it after Agnes restarts: use the banner at the top of the page.',
    pendingChange === 'server' &&
      "The key saved here is removed. Chat switches to the server's own key after Agnes restarts: use the banner at the top of the page.",
    pendingChange === 'removed' &&
      'The key is removed. Chat stops using it after Agnes restarts: use the banner at the top of the page.',
    key.set &&
      !r.enabled &&
      'Next: turn on Web chat in Essentials above and save. Chat starts after Agnes restarts.',
    failure &&
      `${failure.text}${r.llm_runtime?.detail ? ` (${r.llm_runtime.detail})` : ''} If you have just replaced the key, this clears once Agnes restarts and chat uses it.`,
  ].filter(Boolean) as string[]
  return (
    <TrackedConnectionCard
      id="card-chat-section"
      ready={key.set || keyless}
      config={fingerprint(key.set, r.llm_provider, r.provider)}
      title="Chat key"
      about="Chat uses its own AI key, separate from the main AI key that powers summaries and checks."
      status={status}
      note={notes.length ? notes.map((n) => <p key={n}>{n}</p>) : undefined}
      keyField={
        usesGateway || (keyless && !key.set)
          ? undefined
          : {
              label: 'Anthropic key for chat',
              stored: key.set,
              placeholder: key.set ? 'Paste a new key to replace it' : 'sk-ant-…',
              hint: 'Chat starts using a new key after Agnes restarts.',
              validate: (v) =>
                v.startsWith('sk-ant-')
                  ? undefined
                  : "That isn't an Anthropic key. Anthropic keys start with sk-ant-.",
              lockedReason:
                r.anthropic_api_key_source === 'server'
                  ? 'Set on the server (ANTHROPIC_API_KEY). Ask whoever runs it to change it.'
                  : undefined,
              onRemove:
                r.anthropic_api_key_source === 'page'
                  ? async () => {
                      await client.removeChatKey()
                      await queryClient.invalidateQueries({ queryKey: ['server-config'] })
                      return r.anthropic_api_key_server_fallback
                        ? "Removed. Chat goes back to the server's own key."
                        : "Removed. Chat can't answer until a new key is added."
                    }
                  : undefined,
              removeNote: r.anthropic_api_key_server_fallback
                ? 'Chat goes back to the key the server has of its own.'
                : "Chat can't answer until a new key is added.",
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

export const chatModules: ConnectionModule[] = [
  {
    area: 'chat',
    replaces: ['chat-section'],
    render: ({ client }) => <ChatKeyConnection client={client} />,
  },
]
