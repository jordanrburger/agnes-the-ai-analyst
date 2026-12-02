import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { guardOn, readBootstrap } from '../../bootstrap'
import { appMenuApi } from '../app-menu/api'
import type { AppMenuSection } from '../app-menu/types'
import { chatApi, type PickerAgent, type RailConversation } from '../chat/api'

export type PastTurn = components['schemas']['PastTurnOut']

export interface QuickSources {
  agents: PickerAgent[]
  conversations: RailConversation[]
  pages?: AppMenuSection[]
}

export const quickSearchKeys = {
  sources: ['quick-search', 'sources'] as const,
  messages: (q: string) => ['quick-search', 'messages', q] as const,
}

const MESSAGE_LIMIT = 8

const appMenuOn = (): boolean => {
  try {
    return readBootstrap().switches?.agent_data_app_access === true
  } catch {
    return false
  }
}

const settle = async <T>(promise: Promise<T>, fallback: T): Promise<T> => {
  try {
    return await promise
  } catch {
    return fallback
  }
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null

const profilesOff = (error: unknown): boolean => {
  if (!(error instanceof ApiError) || error.status !== 403 || !isRecord(error.detail)) return false
  const detail = error.detail.detail
  return isRecord(detail) && detail.kind === 'agent_profiles_disabled'
}

const unlessProfilesOff = async <T>(promise: Promise<T>, fallback: T): Promise<T> => {
  try {
    return await promise
  } catch (error) {
    if (profilesOff(error)) return fallback
    throw error
  }
}

export const quickSearchApi = (api: ApiClient) => {
  const chat = chatApi(api)
  return {
    sources: async (): Promise<QuickSources> => {
      const [agents, conversations, pages] = await Promise.all([
        unlessProfilesOff(chat.agents(), []),
        guardOn('agent_conversations') ? settle(chat.rail(), []) : [],
        appMenuOn()
          ? settle(
              appMenuApi(api)
                .list()
                .then((menu) => menu.sections),
              [],
            )
          : Promise.resolve([]),
      ])
      return { agents, conversations, pages }
    },
    messages: async (q: string): Promise<PastTurn[]> =>
      (
        await unwrap(
          api.GET('/api/me/conversations/search', { params: { query: { q, k: MESSAGE_LIMIT } } }),
        )
      ).results,
  }
}

const MESSAGE_REFUSALS: Record<string, string> = {
  memory_off_for_session:
    'Messages are not searched here because this conversation was started without memory.',
  memory_off_for_user:
    "Messages are not searched because you chose Don't remember in your memory settings.",
  memory_unavailable: 'Messages are not searched because personal memory is off on this instance.',
  chat_not_granted: 'You have no chat access, so there are no messages to search.',
  not_a_person: 'Messages can only be searched from your own signed-in session.',
}

const refusalCode = (detail: unknown): string =>
  typeof detail === 'object' &&
  detail !== null &&
  'code' in detail &&
  typeof detail.code === 'string'
    ? detail.code
    : ''

export const messageSearchRefusal = (error: unknown): string =>
  MESSAGE_REFUSALS[error instanceof ApiError ? refusalCode(error.detail) : ''] ??
  "Couldn't search messages. Try again in a moment."
