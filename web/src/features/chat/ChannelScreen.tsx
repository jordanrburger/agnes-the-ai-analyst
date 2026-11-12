import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { StateView } from '../../patterns'
import { ChannelSection } from './channel/ChannelBody'
import { channelKeys, channelViewApi } from './channel/channelApi'
import { LOAD_CHANNEL_FAILED } from './channel/channelCopy'
import { ChannelView } from './channel/ChannelView'
import { LockedView } from './channel/LockedView'
import { reloadRail } from './railBridge'
import { useViewportRest } from './useViewportRest'

export const ChannelScreen = ({
  api,
  channelId,
  threadId,
  viewerEmail,
  brand,
  agentPanel,
  channelsOn,
  onThreadChange,
  onLeave,
}: {
  api: ApiClient
  channelId: string
  threadId: string | null
  viewerEmail: string | undefined
  brand: string
  agentPanel: boolean
  channelsOn: boolean
  onThreadChange: (threadId: string | null) => void
  onLeave: () => void
}) => {
  const viewport = useViewportRest()
  const client = useMemo(() => channelViewApi(api), [api])
  const owner = useQuery({
    queryKey: channelKeys.thread(threadId ?? ''),
    queryFn: () => client.thread(threadId ?? ''),
    enabled: channelsOn && threadId !== null,
    retry: false,
    meta: { errorShownInline: true },
  })
  const resolved = threadId ? (owner.data?.channel_id ?? '') : channelId
  return (
    <div
      ref={viewport.ref}
      style={{ height: viewport.height }}
      className="tw:flex tw:min-h-0 tw:flex-col"
    >
      {!channelsOn ? (
        <ChannelSection>
          <LockedView code="chat_channels_disabled" onLeave={onLeave} />
        </ChannelSection>
      ) : !resolved ? (
        <StateView
          state={owner.isError ? 'failed' : 'loading'}
          message={owner.isError ? LOAD_CHANNEL_FAILED : 'Loading channel…'}
        />
      ) : (
        <ChannelView
          api={api}
          channelId={resolved}
          threadId={threadId}
          viewerEmail={viewerEmail}
          brand={brand}
          agentPanel={agentPanel}
          onThreadChange={onThreadChange}
          onRailChange={reloadRail}
          onLeave={onLeave}
        />
      )}
    </div>
  )
}
