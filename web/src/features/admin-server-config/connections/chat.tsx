import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AppLink } from '../../../patterns/AppLink'
import { areaHref } from '../model'
import type { ConnectionKey, ConnectionTone } from '../../../patterns/ConnectionCard'
import {
  CHAT_READINESS_QUERY_KEY,
  OVERVIEW_QUERY_KEY,
  type ChatReadiness,
  type ServerConfigApi,
  type SettingsResponse,
} from '../api'
import {
  fingerprint,
  Loading,
  text,
  TrackedConnectionCard,
  valueOf,
  type ConnectionModule,
} from './shared'

const PROVIDER_KEYS = 'chat_provider_keys'
const PROVIDER_KEY_NOTE =
  "The provider chat's models come from has no key yet. Add it under AI providers in the AI area."
const PROVIDER_KEY_BLOCK = "Add the provider's key under AI providers first."

const CHAT_NEEDS: Record<string, string> = {
  anthropic_api_key: 'the chat key',
  jwt_secret_key: 'a sign-in secret on the server (JWT_SECRET_KEY)',
  kai_host_jwt_secret: 'the chat engine secret on the server (KAI_HOST_JWT_SECRET)',
  apps_runner_token: 'the sandbox runner token on the server (APPS_RUNNER_TOKEN)',
  chat_docker_image: 'the chat sandbox image',
  vertex_project_id: 'the Google Cloud project for chat',
  vertex_region: 'the Google Cloud region for chat',
  google_credentials: 'Google Cloud credentials on the server',
  main_ai_key: "the main provider's key",
}

const GATEWAY_NEEDS = new Set([
  'chat_llm_gateway_switch',
  'chat_gateway_base_url',
  'chat_gateway_api_key',
])

const GATEWAY_SWITCH_KEY = 'features.chat_llm_gateway_enabled'
const PROVIDER_KEY = 'chat.llm.provider'
const MAIN = 'main'
const AI_AREA_HREF = areaHref('ai', 'ai.api_key')
const GATEWAY_ADDRESS_KEY = 'chat.llm.gateway.base_url'

const GATEWAY_FAILURE: Record<string, { status: string; text: string }> = {
  auth_invalid: {
    status: 'Key turned down',
    text: 'Your LLM gateway turned the key down: it is wrong, expired or lacks permission.',
  },
  credit_exhausted: {
    status: 'Account out of credit',
    text: 'Your LLM gateway says the AI company account behind it has run out of credit.',
  },
  provider_error: {
    status: 'AI service problem',
    text: 'Your LLM gateway had an outage or rate-limited chat. It usually clears by itself.',
  },
}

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

function ChatGatewayConnection({
  r,
  client,
  switchLabel,
  pending,
}: {
  r: ChatReadiness
  client: ServerConfigApi
  switchLabel: string
  pending: boolean
}) {
  const queryClient = useQueryClient()
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['server-config'] })
  const switchOn = !!r.secrets.chat_llm_gateway_switch?.set
  const addressSet = !!r.secrets.chat_gateway_base_url?.set
  const keySet = !!r.secrets.chat_gateway_api_key?.set
  const ready = switchOn && addressSet && keySet
  const otherNeeds = r.missing
    .filter((m) => m !== 'anthropic_api_key' && !GATEWAY_NEEDS.has(m))
    .map((m) => CHAT_NEEDS[m] ?? m)
  const failureCopy = pending ? CHAT_FAILURE : GATEWAY_FAILURE
  const failure = r.llm_runtime
    ? (failureCopy[r.llm_runtime.reason] ?? failureCopy.provider_error)
    : null
  const turnOn = `Turn on “${switchLabel}” under Advanced settings below.`
  const firstStep = !switchOn
    ? turnOn
    : !addressSet
      ? 'Set the gateway address first.'
      : !keySet
        ? "Add the gateway's key first."
        : pending
          ? 'Chat uses your LLM gateway only after Agnes restarts.'
          : undefined
  let status: { tone: ConnectionTone; text: string }
  if (pending)
    status = ready
      ? { tone: 'warn', text: 'Saved, applies after restart' }
      : { tone: 'off', text: 'Not set up' }
  else if (r.enabled && (!ready || otherNeeds.length))
    status = { tone: 'bad', text: 'Chat is missing something' }
  else if (!ready) status = { tone: 'off', text: 'Not set up' }
  else if (failure)
    status = {
      tone: failure.status === 'AI service problem' ? 'warn' : 'bad',
      text: failure.status,
    }
  else status = { tone: r.enabled ? 'ok' : 'off', text: 'Uses your LLM gateway' }
  const notes = [
    pending
      ? 'Chat moves to your LLM gateway after Agnes restarts: use the banner at the top of the page. Until then it keeps calling the AI company directly.'
      : "Chat runs through your LLM gateway here, with the gateway's own key, so it doesn't use an Anthropic key.",
    !switchOn && turnOn,
    !addressSet &&
      'Enter the LLM gateway address under Advanced settings below. Whoever runs the server adds its host to AGNES_LLM_BASE_URL_HOST_ALLOWLIST.',
    switchOn && !keySet && "Add the gateway's key below.",
    otherNeeds.length > 0 &&
      `Chat also needs ${otherNeeds.join(', ')}. That is set on the server; ask whoever runs it.`,
    ready &&
      !r.enabled &&
      'Next: turn on Web chat in Essentials above and save. Chat starts after Agnes restarts.',
    failure &&
      (pending
        ? failure.text
        : `${failure.text} The note clears once the gateway answers chat again.`),
  ].filter(Boolean) as string[]
  const gatewayKey: ConnectionKey = {
    label: 'LLM gateway key',
    stored: keySet,
    placeholder: keySet ? 'Paste a new key to replace it' : 'The key your gateway issued for Agnes',
    hint: 'Chat uses a new key from its next call.',
    lockedReason: switchOn ? undefined : turnOn,
    onSave: async (value) => {
      await client.saveChatGatewayKey(value)
      await refresh()
      return addressSet && !pending ? 'Saved. Testing it now…' : 'Saved.'
    },
    onRemove: keySet
      ? async () => {
          await client.removeChatGatewayKey()
          await refresh()
          return "Removed. Chat on the gateway can't answer until a new key is added."
        }
      : undefined,
    removeNote: "Chat on the gateway can't answer until a new key is added.",
  }
  const anthropicKey: ConnectionKey | undefined = pending
    ? r.secrets.anthropic_api_key?.set
      ? anthropicKeyField(r, client, refresh)
      : undefined
    : r.anthropic_api_key_source === 'page'
      ? {
          ...anthropicKeyField(r, client, refresh),
          hint: 'Not used while chat runs through your LLM gateway.',
          removeNote:
            'Chat runs through your LLM gateway, so removing this key does not change chat.',
          onRemove: async () => {
            await client.removeChatKey()
            await refresh()
            return 'Removed. Chat is not affected.'
          },
          onSave: async (value) => {
            await client.saveChatKey(value)
            await refresh()
            return 'Saved. Chat keeps running through your LLM gateway.'
          },
        }
      : undefined
  return (
    <TrackedConnectionCard
      id="card-chat-section"
      ready={ready && !pending}
      config={fingerprint(r.llm_provider, r.provider, switchOn, addressSet, keySet)}
      title="Chat key"
      about="Chat sends its model calls to your LLM gateway with the gateway's own key, separate from the main AI key that powers summaries and checks."
      status={status}
      note={notes.map((n) => (
        <p key={n}>{n}</p>
      ))}
      keyFields={anthropicKey ? [gatewayKey, anthropicKey] : [gatewayKey]}
      test={{
        label: 'Test chat',
        blockedReason: firstStep,
        run: () => client.testChatKey(true),
      }}
    />
  )
}

function ChatMainConnection({
  r,
  client,
  pending,
}: {
  r: ChatReadiness
  client: ServerConfigApi
  pending: 'joining' | 'leaving' | null
}) {
  const queryClient = useQueryClient()
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['server-config'] })
  const mainKeyMissing = r.missing.includes('main_ai_key')
  const providerKeyMissing = r.missing.includes(PROVIDER_KEYS)
  const otherNeeds = r.missing
    .filter((m) => m !== 'main_ai_key' && m !== PROVIDER_KEYS)
    .map((m) => CHAT_NEEDS[m] ?? m)
  const failure = r.llm_runtime
    ? (CHAT_FAILURE[r.llm_runtime.reason] ?? CHAT_FAILURE.provider_error)
    : null
  let status: { tone: ConnectionTone; text: string }
  if (pending) status = { tone: 'warn', text: 'Saved, applies after restart' }
  else if (r.enabled && mainKeyMissing) status = { tone: 'bad', text: 'Main provider has no key' }
  else if (r.enabled && (otherNeeds.length || providerKeyMissing))
    status = { tone: 'bad', text: 'Chat is missing something' }
  else if (failure)
    status = {
      tone: failure.status === 'AI service problem' ? 'warn' : 'bad',
      text: failure.status,
    }
  else status = { tone: r.enabled ? 'ok' : 'off', text: 'Uses the main provider' }
  const notes = [
    pending === 'joining' &&
      'Chat moves to the main provider after Agnes restarts: use the banner at the top of the page. Until then it keeps using its own provider.',
    pending === 'leaving' &&
      'Chat goes back to its own provider after Agnes restarts: use the banner at the top of the page. Until then it keeps using the main provider.',
    !pending &&
      mainKeyMissing &&
      "Add the main provider's key in the AI area. Chat uses it from its next call.",
    !pending && providerKeyMissing && PROVIDER_KEY_NOTE,
    otherNeeds.length > 0 &&
      `Chat also needs ${otherNeeds.join(', ')}. That is set on the server; ask whoever runs it.`,
    !pending &&
      !r.enabled &&
      'Next: turn on Web chat in Essentials above and save. Chat starts after Agnes restarts.',
    failure &&
      `${failure.text}${r.llm_runtime?.detail ? ` (${r.llm_runtime.detail})` : ''} The note clears once the main provider answers chat again.`,
  ].filter(Boolean) as string[]
  const chatKey: ConnectionKey | undefined =
    r.anthropic_api_key_source === 'page'
      ? {
          ...anthropicKeyField(r, client, refresh),
          hint: 'Not used while chat runs on the main provider.',
          removeNote: 'Chat runs on the main provider, so removing this key does not change chat.',
          onRemove: async () => {
            await client.removeChatKey()
            await refresh()
            return 'Removed. Chat is not affected.'
          },
          onSave: async (value) => {
            await client.saveChatKey(value)
            await refresh()
            return 'Saved. Chat keeps running on the main provider.'
          },
        }
      : undefined
  return (
    <TrackedConnectionCard
      id="card-chat-section"
      ready={!mainKeyMissing && !providerKeyMissing && !pending}
      config={fingerprint(r.llm_provider, r.provider, MAIN, mainKeyMissing, pending)}
      title="Chat key"
      about="Chat uses the main provider, so it needs no key of its own."
      status={status}
      note={
        <>
          {notes.slice(0, 1).map((n) => (
            <p key={n}>{n}</p>
          ))}
          <p>
            <AppLink href={AI_AREA_HREF}>Open the main provider in the AI area</AppLink>
          </p>
        </>
      }
      keyField={chatKey}
      test={{
        label: 'Test chat',
        blockedReason: pending
          ? 'Chat changes provider only after Agnes restarts.'
          : mainKeyMissing
            ? "Add the main provider's key in the AI area first."
            : providerKeyMissing
              ? PROVIDER_KEY_BLOCK
              : undefined,
        run: client.testChatKey,
      }}
    />
  )
}

function anthropicKeyField(
  r: ChatReadiness,
  client: ServerConfigApi,
  refresh: () => Promise<void>,
): ConnectionKey {
  const set = !!r.secrets.anthropic_api_key?.set
  return {
    label: 'Anthropic key for chat',
    stored: set,
    placeholder: set ? 'Paste a new key to replace it' : 'sk-ant-…',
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
            await refresh()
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
      await refresh()
      return 'Saved. Testing it now…'
    },
  }
}

function ChatKeyConnection({ client, data }: { client: ServerConfigApi; data: SettingsResponse }) {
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
  const savedProvider = text(valueOf(data, PROVIDER_KEY)).toLowerCase()
  if (r.follows_main || savedProvider === MAIN)
    return (
      <ChatMainConnection
        r={r}
        client={client}
        pending={
          r.follows_main === (savedProvider === MAIN)
            ? null
            : r.follows_main
              ? 'leaving'
              : 'joining'
        }
      />
    )
  const pending = r.llm_provider !== 'gateway' && savedProvider === 'gateway'
  if (r.llm_provider === 'gateway' || pending)
    return (
      <ChatGatewayConnection
        key={fingerprint(
          pending,
          r.secrets.chat_llm_gateway_switch?.set,
          text(valueOf(data, GATEWAY_ADDRESS_KEY)),
        )}
        r={r}
        client={client}
        pending={pending}
        switchLabel={
          data.settings.find((s) => s.key === GATEWAY_SWITCH_KEY)?.label ??
          'Chat through your LLM gateway'
        }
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
  const withoutClaude = !!r.runs_without_claude
  const keyless = usesGoogle || (r.enabled && !key.required)
  const providerKeyMissing = r.missing.includes(PROVIDER_KEYS)
  const otherNeeds = r.missing
    .filter((m) => m !== 'anthropic_api_key' && m !== PROVIDER_KEYS)
    .map((m) => CHAT_NEEDS[m] ?? m)
  const failure = r.llm_runtime
    ? (CHAT_FAILURE[r.llm_runtime.reason] ?? CHAT_FAILURE.provider_error)
    : null
  let status: { tone: ConnectionTone; text: string }
  if (r.enabled && r.missing.includes('anthropic_api_key'))
    status = { tone: 'bad', text: "Missing, chat can't answer" }
  else if (r.enabled && (otherNeeds.length || providerKeyMissing))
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
  else if (keyless) status = { tone: r.enabled ? 'ok' : 'off', text: 'No key needed' }
  else if (key.set) status = { tone: 'off', text: 'Key saved, not tested' }
  else status = { tone: 'off', text: 'Not set up' }
  const notes = [
    keyless &&
      !withoutClaude &&
      (usesGoogle
        ? "Chat runs through Google Cloud here, so it doesn't need a key of its own."
        : "Chat signs in to the AI company with the server's own identity here, so it needs no key."),
    providerKeyMissing && PROVIDER_KEY_NOTE,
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
      about={
        withoutClaude
          ? 'Chat needs a key only for Claude models. Every model it picks by itself comes from a named provider here.'
          : 'Chat uses its own AI key, separate from the main AI key that powers summaries and checks.'
      }
      status={status}
      note={notes.length ? notes.map((n) => <p key={n}>{n}</p>) : undefined}
      keyField={
        keyless && !key.set
          ? undefined
          : anthropicKeyField(r, client, () =>
              queryClient.invalidateQueries({ queryKey: ['server-config'] }),
            )
      }
      test={{
        label: 'Test chat',
        blockedReason: providerKeyMissing
          ? PROVIDER_KEY_BLOCK
          : key.set || keyless
            ? undefined
            : 'Add a key first.',
        run: () => client.testChatKey(false, withoutClaude),
      }}
    />
  )
}

export const chatModules: ConnectionModule[] = [
  {
    area: 'chat',
    replaces: ['chat-section'],
    render: ({ client, data }) => <ChatKeyConnection client={client} data={data} />,
  },
]
