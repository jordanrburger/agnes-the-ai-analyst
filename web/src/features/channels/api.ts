import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

type Schemas = components['schemas']

export type Channel = Schemas['ChatChannelOut']
export type ChannelMember = Schemas['ChatChannelMemberOut']
export type ChannelScopeItem = Schemas['ChatChannelScopeItemOut']
export type AgentOption = Schemas['ChatChannelAgentOptionOut']
export type ScopeOptions = Schemas['ChatChannelScopeOptionsOut']
export type ChannelRole = 'owner' | 'manager' | 'member'
export type ScopeType = 'data_package' | 'table' | 'collection'

export interface ScopePick {
  type: ScopeType
  id: string
}

export interface NewChannelInput {
  name: string
  description: string
  agent: string
  scope: ScopePick[]
}

export function channelPath(id: string): string {
  return `/chat?channel=${encodeURIComponent(id)}`
}

export function settingsPath(id: string): string {
  return `/channels/${encodeURIComponent(id)}/settings`
}

export const NEW_CHANNEL_PATH = '/channels/new'

export function channelsApi(api: ApiClient) {
  const path = (channel_id: string) => ({ params: { path: { channel_id } } })
  return {
    agentOptions: async (): Promise<AgentOption[]> =>
      (await unwrap(api.GET('/api/v1/chat-channels/agent-options'))).data,
    scopeOptions: (agent: string): Promise<ScopeOptions> =>
      unwrap(
        api.GET('/api/v1/chat-channels/agent-options/{agent_ref}/scope', {
          params: { path: { agent_ref: agent } },
        }),
      ),
    create: (body: NewChannelInput): Promise<Channel> =>
      unwrap(api.POST('/api/v1/chat-channels', { body: { ...body, context_mode: 'floor' } })),
    get: (id: string): Promise<Channel> =>
      unwrap(api.GET('/api/v1/chat-channels/{channel_id}', path(id))),
    members: async (id: string): Promise<ChannelMember[]> =>
      (await unwrap(api.GET('/api/v1/chat-channels/{channel_id}/members', path(id)))).data,
    scope: async (id: string): Promise<ChannelScopeItem[]> =>
      (await unwrap(api.GET('/api/v1/chat-channels/{channel_id}/scope', path(id)))).data,
    rename: (id: string, body: { name: string; description: string }): Promise<Channel> =>
      unwrap(api.PATCH('/api/v1/chat-channels/{channel_id}', { ...path(id), body })),
    archive: (id: string): Promise<Channel> =>
      unwrap(
        api.PATCH('/api/v1/chat-channels/{channel_id}', { ...path(id), body: { archived: true } }),
      ),
    remove: (id: string): Promise<unknown> =>
      unwrap(api.DELETE('/api/v1/chat-channels/{channel_id}', path(id))),
    addMember: (id: string, body: { email: string; role: ChannelRole }): Promise<ChannelMember> =>
      unwrap(api.POST('/api/v1/chat-channels/{channel_id}/members', { ...path(id), body })),
    setRole: (id: string, userId: string, role: ChannelRole): Promise<ChannelMember> =>
      unwrap(
        api.PATCH('/api/v1/chat-channels/{channel_id}/members/{member_user_id}', {
          params: { path: { channel_id: id, member_user_id: userId } },
          body: { role },
        }),
      ),
    removeMember: (id: string, userId: string): Promise<unknown> =>
      unwrap(
        api.DELETE('/api/v1/chat-channels/{channel_id}/members/{member_user_id}', {
          params: { path: { channel_id: id, member_user_id: userId } },
        }),
      ),
  }
}

export type ChannelsClient = ReturnType<typeof channelsApi>
