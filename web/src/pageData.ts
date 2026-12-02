import type { ApiClient } from './api/client'
import { currentIdentity, responseMatchesIdentity } from './api/identityChange'
import { sessionFetch } from './api/sessionExpiry'
import { type Bootstrap, BootstrapSchema, routeEntryFor } from './bootstrap'

type PageFields = Partial<Bootstrap>
type RouteEntry = Bootstrap['routes'][number] | undefined

interface PageLoader {
  fields: (keyof Bootstrap)[]
  applies: (bootstrap: Bootstrap, pathname: string, entry: RouteEntry) => boolean
  load: (api: ApiClient) => Promise<Record<string, unknown>>
}

const ARTIFACT_GUARDS = new Set(['artifacts', 'artifact_web_editor', 'artifact_sheets'])
const CHAT_SESSION = /^[A-Za-z0-9_-]{1,128}$/

async function data<T>(answer: Promise<{ data?: T; response: Response }>): Promise<T | undefined> {
  const { data: body, response } = await answer
  return response.ok ? body : undefined
}

const ARTIFACT_SETTINGS_AGE_MS = 30_000
const preparedArtifactSettings = new WeakMap<
  ApiClient,
  {
    identity: string
    startedAt: number
    result: Promise<PageFields>
  }
>()

declare global {
  interface Window {
    __agnesArtifactSettings?: {
      identity: string
      url: string
      at: number
      response: Promise<Response | null>
    }
  }
}

async function artifactsSettings(
  api: ApiClient,
  identity?: string,
  early?: (request: Request) => Promise<Response>,
): Promise<PageFields> {
  const result = await api.GET('/api/page-data/artifacts', {
    cache: identity ? 'no-store' : undefined,
    fetch: early,
  })
  if (!result.response.ok || (identity && !responseMatchesIdentity(result.response, identity)))
    return {}
  return valid({ artifacts: result.data })
}

function freshArtifactSettings(api: ApiClient, identity: string) {
  const prepared = preparedArtifactSettings.get(api)
  if (
    identity &&
    prepared?.identity === identity &&
    Date.now() - prepared.startedAt < ARTIFACT_SETTINGS_AGE_MS
  )
    return prepared
}

export function prepareArtifactSettings(api: ApiClient, identity: string): Promise<PageFields> {
  const cached = freshArtifactSettings(api, identity)
  if (cached) return cached.result
  const result = artifactsSettings(api, identity).catch(() => ({}))
  preparedArtifactSettings.set(api, { identity, startedAt: Date.now(), result })
  return result
}

function adoptEarlyArtifactSettings(api: ApiClient): void {
  const early = typeof window !== 'undefined' ? window.__agnesArtifactSettings : undefined
  if (!early) return
  delete window.__agnesArtifactSettings
  if (!early.identity || currentIdentity() !== early.identity) return
  const result = artifactsSettings(api, early.identity, async (request) => {
    if (request.url === early.url && !request.headers.has('Authorization')) {
      const response = await early.response
      if (response) return response
    }
    return sessionFetch(request)
  }).catch(() => ({}))
  preparedArtifactSettings.set(api, { identity: early.identity, startedAt: early.at, result })
}

async function loadArtifactSettings(api: ApiClient): Promise<PageFields> {
  adoptEarlyArtifactSettings(api)
  const identity = currentIdentity()
  const prepared = freshArtifactSettings(api, identity)
  preparedArtifactSettings.delete(api)
  if (prepared) {
    const result = await prepared.result
    if (result.artifacts && currentIdentity() === identity) return result
  }
  return artifactsSettings(api)
}

export const PAGE_LOADERS: Record<string, PageLoader> = {
  settings: {
    fields: ['settings'],
    applies: (b, pathname) =>
      b.user.id !== null && (pathname.startsWith('/settings/') || pathname === '/computers'),
    load: async (api) => ({ settings: await data(api.GET('/api/page-data/settings')) }),
  },
  memory_review: {
    fields: ['memory_review'],
    applies: (b, pathname) =>
      b.user.id !== null &&
      (pathname.startsWith('/admin/improvement') || pathname === '/admin/session-analysis'),
    load: async (api) => ({ memory_review: await data(api.GET('/api/page-data/memory-review')) }),
  },
  artifacts: {
    fields: ['artifacts'],
    applies: (_b, _pathname, entry) => ARTIFACT_GUARDS.has(entry?.guard ?? ''),
    load: loadArtifactSettings,
  },
  chat: {
    fields: [
      'artifacts',
      'agent_conversations',
      'web_journey_metrics',
      'user_memory',
      'chat_media_upload',
      'chat_pin_to_home',
      'voice',
      'chat_stream_block_sealing',
      'chat_merge_follow_ups',
      'chat_quick_choices',
      'chat_question_offers',
      'chat_decision_offers',
      'chat_message_max_chars',
    ],
    applies: (_b, pathname, entry) =>
      entry?.guard === 'chat' || pathname.replace(/\/$/, '') === '/agents',
    load: async (api) => {
      const chat = await data(api.GET('/api/page-data/chat'))
      if (!chat) return {}
      return {
        artifacts: chat.artifacts,
        agent_conversations: chat.agent_conversations,
        web_journey_metrics: chat.web_journey_metrics,
        user_memory: chat.user_memory,
        chat_media_upload: chat.media_upload,
        chat_pin_to_home: chat.pin_to_home,
        voice: chat.voice,
        chat_stream_block_sealing: chat.stream_block_sealing,
        chat_merge_follow_ups: chat.merge_follow_ups,
        chat_quick_choices: chat.quick_choices,
        chat_question_offers: chat.question_offers,
        chat_decision_offers: 'decision_offers' in chat && chat.decision_offers === true,
        chat_message_max_chars: chat.message_max_chars,
      }
    },
  },
  personal_agent: {
    fields: ['agent_conversations', 'standing_instructions'],
    applies: (_b, pathname) => pathname === '/me/artifact-updates',
    load: async (api) => (await data(api.GET('/api/page-data/artifact-updates'))) ?? {},
  },
  home: {
    fields: ['home'],
    applies: (_b, pathname) => pathname === '/dashboard',
    load: async (api) => ({ home: await data(api.GET('/api/page-data/home')) }),
  },
  password: {
    fields: ['password'],
    applies: (b, _pathname, entry) => b.user.id !== null && entry?.guard === 'password_change',
    load: async (api) => {
      const profile = await data(api.GET('/api/me/profile'))
      return profile ? { password: { has_password: profile.account.has_password ?? false } } : {}
    },
  },
}

function valid(fields: Record<string, unknown>): PageFields {
  const shape = BootstrapSchema.shape as Record<
    string,
    { safeParse: (v: unknown) => { success: boolean } }
  >
  return Object.fromEntries(
    Object.entries(fields).filter(
      ([key, value]) => value !== undefined && shape[key]?.safeParse(value).success === true,
    ),
  )
}

export async function loadPage(api: ApiClient, kind: string): Promise<PageFields> {
  const loader = PAGE_LOADERS[kind]
  return loader ? valid(await loader.load(api).catch(() => ({}))) : {}
}

export function chatReturn(search: URLSearchParams): Bootstrap['chat_return'] {
  const session = search.get('from_chat') ?? ''
  return CHAT_SESSION.test(session)
    ? { href: `/chat?session=${encodeURIComponent(session)}`, label: 'Conversation' }
    : undefined
}

export async function pageBootstrap(
  bootstrap: Bootstrap,
  api: ApiClient,
  loaded: Map<string, PageFields>,
  pathname: string,
  searchStr: string,
): Promise<Bootstrap> {
  const entry = routeEntryFor(bootstrap, pathname)
  const wanted = Object.entries(PAGE_LOADERS).filter(
    ([, loader]) =>
      loader.applies(bootstrap, pathname, entry) &&
      loader.fields.some((field) => bootstrap[field] === undefined),
  )
  for (const kind of loaded.keys()) {
    if (!wanted.some(([name]) => name === kind)) loaded.delete(kind)
  }
  await Promise.all(
    wanted
      .filter(([kind]) => !loaded.has(kind))
      .map(async ([kind]) => {
        loaded.set(kind, await loadPage(api, kind))
      }),
  )
  const page = Object.assign({}, ...wanted.map(([kind]) => loaded.get(kind) ?? {})) as PageFields
  const back = bootstrap.chat_return ?? chatReturn(new URLSearchParams(searchStr))
  return back ? { ...bootstrap, ...page, chat_return: back } : { ...bootstrap, ...page }
}
