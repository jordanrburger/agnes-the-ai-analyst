import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type Landing = components['schemas']['ChatLanding']
export type AgentReachBlock = components['schemas']['LandingAgentReach']
export type LandingCapabilities = components['schemas']['LandingCapabilities']
export type LandingStarter = components['schemas']['LandingStarter']
export type ConnectionIssue = components['schemas']['LandingConnectionIssue']
export type Journey = components['schemas']['JourneyState']
export type JourneyPatch = components['schemas']['JourneyUpdateBody']
export type SharedAgentReach = components['schemas']['AgentReachResponse']

export const DEFAULT_REACH_KEY = '__default__'

export const landingApi = (api: ApiClient) => ({
  landing: (preview: string | null): Promise<Landing> =>
    unwrap(api.GET('/api/chat/landing', { params: { query: preview ? { preview } : {} } })),
  journey: (): Promise<Journey> => unwrap(api.GET('/api/chat/journey')),
  patchJourney: (body: JourneyPatch): Promise<Journey> =>
    unwrap(api.PUT('/api/chat/journey', { body })),
  markThreadRead: (sessionId: string, seq: number): Promise<unknown> =>
    unwrap(
      api.POST('/api/v1/agent-threads/{session_id}/read', {
        params: { path: { session_id: sessionId } },
        body: { seq },
      }),
    ),
  markMainRead: (agentId: string, seq: number): Promise<unknown> =>
    unwrap(
      api.POST('/api/v1/agents/{agent_id}/conversation/read', {
        params: { path: { agent_id: agentId } },
        body: { seq },
      }),
    ),
  release: (chatId: string): Promise<unknown> =>
    unwrap(
      api.PUT('/api/chat/sessions/{chat_id}/archived', {
        params: { path: { chat_id: chatId } },
        body: { archived: true },
      }),
    ),
  telegramLinked: async (): Promise<boolean> =>
    (await unwrap(api.GET('/api/telegram/status'))).linked,
  verifyTelegram: (code: string): Promise<unknown> =>
    unwrap(api.POST('/api/telegram/verify', { body: { code } })),
  agentReach: (agentId: string): Promise<SharedAgentReach> =>
    unwrap(api.GET('/api/v1/agents/{agent_id}/reach', { params: { path: { agent_id: agentId } } })),
})

export type LandingApi = ReturnType<typeof landingApi>
