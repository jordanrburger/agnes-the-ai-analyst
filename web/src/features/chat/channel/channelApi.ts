import type { ApiClient } from '../../../api/client'
import { unwrap } from '../../../api/errors'
import type { components } from '../../../api/schema'
import { channelsApi } from '../../channels/api'

type Schemas = components['schemas']

export type ChannelThread = Schemas['ChatChannelThreadOut']
export type ChannelMessage = Schemas['ChatChannelMessageOut']
export type MessagePage = Schemas['ChatChannelMessageListOut']
export type ThreadState = Schemas['ChatChannelThreadStateOut']
export type ChannelTurn = Schemas['ChatChannelTurnOut']
export type PostedMessage = Schemas['ChatChannelPostedMessageOut']
export type ReadResult = Schemas['ChatChannelReadOut']

export const channelViewApi = (api: ApiClient) => {
  const channels = channelsApi(api)
  const thread = (thread_id: string) => ({ params: { path: { thread_id } } })
  return {
    channel: channels.get,
    members: channels.members,
    threads: async (channelId: string, includeClosed: boolean): Promise<ChannelThread[]> =>
      (
        await unwrap(
          api.GET('/api/v1/chat-channels/{channel_id}/threads', {
            params: { path: { channel_id: channelId }, query: { include_closed: includeClosed } },
          }),
        )
      ).data,
    createThread: (channelId: string, title: string): Promise<ChannelThread> =>
      unwrap(
        api.POST('/api/v1/chat-channels/{channel_id}/threads', {
          params: { path: { channel_id: channelId } },
          body: { title },
        }),
      ),
    thread: (threadId: string): Promise<ChannelThread> =>
      unwrap(api.GET('/api/v1/chat-channel-threads/{thread_id}', thread(threadId))),
    updateThread: (
      threadId: string,
      body: { title?: string; closed?: boolean },
    ): Promise<ChannelThread> =>
      unwrap(api.PATCH('/api/v1/chat-channel-threads/{thread_id}', { ...thread(threadId), body })),
    messages: (threadId: string, afterSeq: number, limit: number): Promise<MessagePage> =>
      unwrap(
        api.GET('/api/v1/chat-channel-threads/{thread_id}/messages', {
          params: { path: { thread_id: threadId }, query: { after_seq: afterSeq, limit } },
        }),
      ),
    state: (threadId: string): Promise<ThreadState> =>
      unwrap(api.GET('/api/v1/chat-channel-threads/{thread_id}/state', thread(threadId))),
    post: (threadId: string, text: string): Promise<PostedMessage> =>
      unwrap(
        api.POST('/api/v1/chat-channel-threads/{thread_id}/messages', {
          ...thread(threadId),
          body: { text, mention_agent: false },
        }),
      ),
    markRead: (threadId: string, seq: number): Promise<ReadResult> =>
      unwrap(
        api.POST('/api/v1/chat-channel-threads/{thread_id}/read', {
          ...thread(threadId),
          body: { seq },
        }),
      ),
    stop: (turnId: string): Promise<ChannelTurn> =>
      unwrap(
        api.POST('/api/v1/chat-channel-turns/{turn_id}/stop', {
          params: { path: { turn_id: turnId } },
        }),
      ),
    panel: (agentId: string): Promise<unknown> =>
      unwrap(
        api.GET('/api/v1/agents/{agent_id}/panel', { params: { path: { agent_id: agentId } } }),
      ),
  }
}

export type ChannelViewClient = ReturnType<typeof channelViewApi>

export const channelKeys = {
  channel: (id: string) => ['chat-channel', id] as const,
  members: (id: string) => ['chat-channel', id, 'members'] as const,
  threadsOf: (id: string) => ['chat-channel', id, 'threads'] as const,
  threads: (id: string, closed: boolean) => ['chat-channel', id, 'threads', closed] as const,
  panel: (agentId: string) => ['chat-channel', 'agent-panel', agentId] as const,
  thread: (id: string) => ['chat-channel-thread', id] as const,
  feed: (id: string) => ['chat-channel-thread', id, 'feed'] as const,
}
