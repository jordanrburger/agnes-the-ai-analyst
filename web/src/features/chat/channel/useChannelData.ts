import { useQuery } from '@tanstack/react-query'
import type { Channel, ChannelMember } from '../../channels/api'
import { channelKeys, type ChannelThread, type ChannelViewClient } from './channelApi'
import { listDelay } from './poll'
import { usePollBackoff } from './usePollBackoff'

const POLLED = {
  retry: false,
  refetchOnWindowFocus: true,
  meta: { errorShownInline: true },
} as const

export interface ChannelData {
  channel: Channel | undefined
  channelPending: boolean
  channelError: unknown
  members: ChannelMember[]
  threads: ChannelThread[] | undefined
  threadsError: unknown
  doneThreads: ChannelThread[] | undefined
  doneThreadsError: unknown
  panelAllowed: boolean
  refetchMembers: () => void
}

export const useChannelData = (
  client: ChannelViewClient,
  channelId: string,
  doneOpen: boolean,
  agentPanel: boolean,
): ChannelData => {
  const channelPoll = usePollBackoff(listDelay)
  const threadsPoll = usePollBackoff(listDelay)
  const donePoll = usePollBackoff(listDelay)
  const membersPoll = usePollBackoff(listDelay)
  const channel = useQuery({
    queryKey: channelKeys.channel(channelId),
    queryFn: channelPoll.track(() => client.channel(channelId)),
    refetchInterval: channelPoll.interval,
    ...POLLED,
  })
  const members = useQuery({
    queryKey: channelKeys.members(channelId),
    queryFn: membersPoll.track(() => client.members(channelId)),
    refetchInterval: membersPoll.interval,
    ...POLLED,
  })
  const threads = useQuery({
    queryKey: channelKeys.threads(channelId, false),
    queryFn: threadsPoll.track(() => client.threads(channelId, false)),
    refetchInterval: threadsPoll.interval,
    ...POLLED,
  })
  const done = useQuery({
    queryKey: channelKeys.threads(channelId, true),
    queryFn: donePoll.track(async () =>
      (await client.threads(channelId, true)).filter((thread) => thread.closed_at),
    ),
    enabled: doneOpen,
    refetchInterval: donePoll.interval,
    ...POLLED,
  })
  const agentId = channel.data?.agent_id
  const panel = useQuery({
    queryKey: channelKeys.panel(agentId ?? ''),
    queryFn: () => client.panel(agentId ?? ''),
    enabled: agentPanel && agentId !== undefined,
    retry: false,
    staleTime: Infinity,
    meta: { errorShownInline: true },
  })
  return {
    channel: channel.data,
    channelPending: channel.isPending,
    channelError: channel.error,
    members: members.data ?? [],
    threads: threads.data,
    threadsError: threads.error,
    doneThreads: done.data,
    doneThreadsError: done.error,
    panelAllowed: panel.isSuccess,
    refetchMembers: () => void members.refetch(),
  }
}
